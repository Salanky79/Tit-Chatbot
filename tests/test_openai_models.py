"""Responses transport, tool turns, vision, JSON output and SSE normalization."""

import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import httpx
from fastapi.testclient import TestClient
from langchain_core.messages import AIMessageChunk, HumanMessage, ToolMessage
from PIL import Image

from tests.openai_support import openai_transport, response_body
import agent
import config as cfg
from api.chat import extract_reasoning_from_chunk, extract_text_from_chunk
from services.accounts.personalization_memory import MemoryActionPlan, _make_memory_llm
from services.chat import followups
from services.images.image_analysis import analyze_image
from services.llm import client


class OpenAIModelsTests(unittest.TestCase):
    def test_home_model_picker_uses_the_current_allowed_models(self):
        from app import app

        browser = TestClient(app)
        self.addCleanup(browser.close)
        page = browser.get("/")
        self.assertEqual(page.status_code, 200)
        picker = page.text.split('id="modelSelect"', 1)[1].split("</select>", 1)[0]
        self.assertEqual(picker.count("<option "), 1)
        self.assertIn('value="gpt-6-luna">GPT-6 Luna</option>', picker)

    def test_shared_client_routes_to_luna_responses_and_keeps_reasoning_default(self):
        requests = []
        def handle(request):
            self.assertEqual(request.url.path, "/v1/responses")
            requests.append(json.loads(request.content))
            return httpx.Response(200, json=response_body("Answer"))
        with openai_transport(handle):
            model = client.create_openai_model(model="old-browser-selection", max_tokens=800)
            self.assertEqual(extract_text_from_chunk(model.invoke("Hello")), "Answer")
            self.assertEqual(model.max_retries, 0)
        self.assertEqual(cfg.MODEL_OPTIONS, {"gpt-6-luna": "GPT-6 Luna"})
        payload = requests[0]
        self.assertEqual(payload["model"], "gpt-6-luna")
        self.assertEqual(payload["max_output_tokens"], 800)
        self.assertFalse(payload["store"])
        self.assertIn("reasoning.encrypted_content", payload["include"])
        for option in ["reasoning_effort", "reasoning", "temperature", "previous_response_id"]:
            self.assertNotIn(option, payload)

    def test_function_call_roundtrip_preserves_stateless_reasoning(self):
        requests = []
        def handle(request):
            payload = json.loads(request.content)
            requests.append(payload)
            if len(requests) == 1:
                output = [
                    {"id": "rs_test", "type": "reasoning", "summary": [],
                     "encrypted_content": "opaque-test-reasoning"},
                    {"id": "fc_test", "type": "function_call", "call_id": "call_test",
                     "name": "lookup", "arguments": "{}", "status": "completed"},
                ]
                return httpx.Response(200, json=response_body("", output=output))
            return httpx.Response(200, json=response_body("Grounded answer"))
        with openai_transport(handle):
            model = client.create_openai_model().bind_tools([{
                "name": "lookup", "description": "Read a local fact",
                "parameters": {"type": "object", "properties": {}},
            }])
            messages = [HumanMessage(content="Look up the fact")]
            first = model.invoke(messages)
            self.assertEqual(first.tool_calls[0]["id"], "call_test")
            final = model.invoke([*messages, first, ToolMessage(content="Local fact", tool_call_id="call_test")])
        self.assertEqual(extract_text_from_chunk(final), "Grounded answer")
        self.assertEqual(requests[0]["tools"][0]["type"], "function")
        self.assertTrue(any(item.get("type") == "function_call_output" for item in requests[1]["input"]))
        self.assertTrue(any(item.get("encrypted_content") == "opaque-test-reasoning"
                            for item in requests[1]["input"]))

    def test_only_public_summary_and_answer_reach_sse_helpers(self):
        chunk = AIMessageChunk(content=[
            {"type": "reasoning", "summary": [{"type": "summary_text", "text": "Public summary"}],
             "encrypted_content": "opaque-private-item"},
            {"type": "text", "text": "Answer"},
        ])
        self.assertEqual(extract_reasoning_from_chunk(chunk), "Public summary")
        self.assertEqual(extract_text_from_chunk(chunk), "Answer")
        tracker = agent._OutputStartedTracker()
        tracker.on_llm_new_token("", chunk=SimpleNamespace(message=chunk))
        self.assertTrue(tracker.output_started)
        opaque = AIMessageChunk(content=[{"type": "reasoning", "summary": [],
                                          "encrypted_content": "opaque-private-item"}])
        self.assertEqual(extract_reasoning_from_chunk(opaque), "")
        self.assertEqual(extract_text_from_chunk(opaque), "")

    def test_responses_stream_produces_normal_answer_chunks_and_usage(self):
        requests = []
        def handle(request):
            requests.append(json.loads(request.content))
            final = response_body("Hello")
            message = final["output"][0]
            events = [
                {"type": "response.created", "response": response_body("", output=[])},
                {"type": "response.output_item.added", "output_index": 0,
                 "item": {**message, "status": "in_progress", "content": []}},
                {"type": "response.content_part.added", "item_id": message["id"],
                 "output_index": 0, "content_index": 0,
                 "part": {"type": "output_text", "text": "", "annotations": []}},
                {"type": "response.output_text.delta", "item_id": message["id"],
                 "output_index": 0, "content_index": 0, "delta": "Hello"},
                {"type": "response.output_item.done", "output_index": 0, "item": message},
                {"type": "response.completed", "response": final},
            ]
            body = "".join(f"event: {e['type']}\ndata: {json.dumps({**e, 'sequence_number': i})}\n\n"
                           for i, e in enumerate(events))
            return httpx.Response(200, headers={"content-type": "text/event-stream"}, text=body)
        with openai_transport(handle):
            chunks = list(client.create_openai_model(streaming=True).stream("Hello"))
        self.assertEqual("".join(extract_text_from_chunk(chunk) for chunk in chunks), "Hello")
        self.assertTrue(any(chunk.usage_metadata for chunk in chunks))
        self.assertEqual(requests[0]["reasoning"], {"summary": "auto"})
        self.assertNotIn("effort", requests[0]["reasoning"])

    def test_vision_uses_responses_image_input_with_the_existing_budget(self):
        requests = []
        def handle(request):
            requests.append(json.loads(request.content))
            return httpx.Response(200, json=response_body("A blue image"))
        with TemporaryDirectory() as directory, openai_transport(handle):
            image = Path(directory) / "blue.png"
            Image.new("RGB", (8, 8), "blue").save(image)
            with patch.object(cfg, "UPLOAD_DIR", directory):
                self.assertEqual(analyze_image(str(image), "What color?"), "A blue image")
        self.assertEqual(requests[0]["max_output_tokens"], cfg.VISION_OUTPUT_TOKENS)
        self.assertTrue(any(part.get("type") == "input_image" for item in requests[0]["input"]
                            for part in item.get("content", []) if isinstance(part, dict)))

    def test_memory_plan_uses_responses_structured_output(self):
        requests = []
        def handle(request):
            requests.append(json.loads(request.content))
            return httpx.Response(200, json=response_body('{"actions": [], "note": "No changes"}'))
        with openai_transport(handle):
            plan = _make_memory_llm(max_tokens=cfg.MEMORY_UPDATE_TOKENS).with_structured_output(
                MemoryActionPlan, method="json_schema", strict=False,
            ).invoke("No memory changes")
        self.assertEqual(plan.actions, [])
        self.assertEqual(requests[0]["text"]["format"]["type"], "json_schema")
        self.assertEqual(requests[0]["max_output_tokens"], cfg.MEMORY_UPDATE_TOKENS)


class AsyncOpenAIModelsTests(unittest.IsolatedAsyncioTestCase):
    async def test_followups_use_async_responses_and_existing_output_budget(self):
        requests = []
        def handle(request):
            requests.append(json.loads(request.content))
            return httpx.Response(200, json=response_body(json.dumps({
                "prompts": ["What is the next step?", "Can you give an example?"],
            })))
        model_class = client.ChatOpenAI
        async with httpx.AsyncClient(transport=httpx.MockTransport(handle)) as http:
            with patch.object(client, "ChatOpenAI", side_effect=lambda **kwargs: model_class(
                **kwargs, api_key="test-only-not-a-real-key", http_async_client=http,
            )):
                prompts = await followups.generate_followup_questions("Explain RAG", "RAG retrieves context.")
        self.assertEqual(len(prompts), 2)
        self.assertEqual(requests[0]["max_output_tokens"], cfg.FOLLOWUP_OUTPUT_TOKENS)
        self.assertEqual(requests[0]["text"]["format"]["type"], "json_schema")


if __name__ == "__main__":
    unittest.main()

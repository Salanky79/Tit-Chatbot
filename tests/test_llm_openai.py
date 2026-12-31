"""OpenAI wire-format and application regressions using in-memory responses only."""

import asyncio
import json
import os
import unittest
from unittest.mock import AsyncMock, Mock, patch

import httpx
import httpx2
from langchain_core.messages import AIMessageChunk, HumanMessage
from openai import DefaultHttpxClient, RateLimitError, AuthenticationError
from pydantic import BaseModel

import config as cfg
from services.llm.client import build_chat_model, normalize_model_name
from services.llm import token_limit_handler as limits
from services.documents import summary_model
from services.documents.summary_planning import SummarySettings
from utils.usage_logging import extract_token_usage


class Answer(BaseModel):
    prompts: list[str]


class OpenAIIntegrationTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.dict(os.environ, {"OPENAI_API_KEY": "offline-test-key"}))

    def client(self, handler, **kwargs):
        transport = httpx2.MockTransport(handler)
        client = DefaultHttpxClient(transport=transport)
        self.addCleanup(client.close)
        return build_chat_model(http_client=client, **kwargs)

    def test_streamed_text_and_token_usage_are_parsed_from_openai_events(self):
        requests = []

        def handle(request):
            payload = json.loads(request.content)
            requests.append(payload)
            self.assertEqual(request.url.host, "api.openai.com")
            self.assertEqual(request.url.path, "/v1/chat/completions")
            parts = [
                {"choices": [{"index": 0, "delta": {"role": "assistant", "content": "Hello"}, "finish_reason": None}]},
                {"choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}]},
                {"choices": [], "usage": {"prompt_tokens": 12, "completion_tokens": 1, "total_tokens": 13}},
            ]
            events = []
            for part in parts:
                part.update(id="offline", object="chat.completion.chunk", created=0, model="gpt-5.4-mini")
                events.append("data: " + json.dumps(part) + "\n\n")
            return httpx2.Response(200, headers={"content-type": "text/event-stream"},
                                   content="".join(events) + "data: [DONE]\n\n")

        chunks = list(self.client(handle, streaming=True).stream([HumanMessage("hello")]))
        self.assertEqual("".join(chunk.text for chunk in chunks), "Hello")
        total = sum(extract_token_usage(chunk)["total_tokens"] for chunk in chunks)
        self.assertEqual(total, 13)
        self.assertTrue(requests[0]["stream_options"]["include_usage"])

    def test_tool_calls_keep_the_application_function_protocol(self):
        from langchain_core.tools import tool

        @tool
        def lookup(query: str) -> str:
            """Look up a fact."""
            return query

        def handle(request):
            payload = json.loads(request.content)
            self.assertEqual(payload["tools"][0]["function"]["name"], "lookup")
            return httpx2.Response(200, json={
                "id": "offline", "object": "chat.completion", "created": 0, "model": "gpt-5.4-mini",
                "choices": [{"index": 0, "finish_reason": "tool_calls", "message": {
                    "role": "assistant", "content": None, "tool_calls": [{"id": "call1", "type": "function",
                    "function": {"name": "lookup", "arguments": '{"query":"fact"}'}}],
                }}],
            })

        result = self.client(handle).bind_tools([lookup]).invoke("Find a fact")
        self.assertEqual(result.tool_calls[0]["name"], "lookup")
        self.assertEqual(result.tool_calls[0]["args"], {"query": "fact"})

    def test_structured_output_is_parsed_by_the_actual_openai_adapter(self):
        def handle(request):
            self.assertEqual(json.loads(request.content)["response_format"]["type"], "json_schema")
            return httpx2.Response(200, json={
                "id": "offline", "object": "chat.completion", "created": 0, "model": "gpt-5.4-mini",
                "choices": [{"index": 0, "finish_reason": "stop", "message": {
                    "role": "assistant", "content": '{"prompts":["First?","Second?"]}',
                }}],
            })

        result = self.client(handle).with_structured_output(Answer, method="json_schema").invoke("Suggest questions")
        self.assertEqual(result.prompts, ["First?", "Second?"])

    def test_all_approved_models_have_safe_parameters_and_legacy_ids_fall_back(self):
        for name in cfg.MODEL_OPTIONS:
            with self.subTest(model=name):
                model = build_chat_model(name, max_tokens=500, temperature=0.2)
                self.assertEqual(model.model_name, name)
                self.assertEqual(model.max_retries, cfg.LLM_MAX_RETRIES)
                self.assertFalse(model.use_responses_api)
                self.assertEqual(model._default_params["max_completion_tokens"], 500)
                self.assertNotIn("reasoning_format", model._default_params)
        self.assertEqual(normalize_model_name("openai/gpt-oss-20b"), cfg.DEFAULT_MODEL)
        self.assertEqual(normalize_model_name(" unknown "), cfg.DEFAULT_MODEL)
        self.assertNotIn("temperature", build_chat_model(reasoning_effort="low", temperature=0.2)._default_params)

    def test_summary_fallback_never_upgrades_even_with_expensive_env_override(self):
        with patch.dict(os.environ, {"SUMMARIZATION_FALLBACK_MODELS": "gpt-5.5,gpt-5.4-mini,gpt-5.4"}):
            self.assertEqual(summary_model.summary_fallback_models("gpt-5.4-mini"), [])
            self.assertEqual(summary_model.summary_fallback_models("gpt-5.4"), ["gpt-5.4-mini"])
            self.assertEqual(summary_model.summary_fallback_models("gpt-5.5"), ["gpt-5.4", "gpt-5.4-mini"])

    def test_quota_authentication_and_schema_errors_do_not_repeat_sdk_call_or_fallback(self):
        response = httpx.Response(429, request=httpx.Request("POST", "https://api.openai.com/v1/chat/completions"))
        codes = ["insufficient_quota", "credit_balance_exhausted", "project_spend_limit_exceeded",
                 "api_key_spend_limit_exceeded", "organization_spend_limit_exceeded", "organization_usage_limit_exceeded"]
        for code in codes:
            with self.subTest(code=code):
                error = RateLimitError("limit", response=response, body={"error": {"code": code}})
                self.assertTrue(limits.is_daily_token_limit(error))
                self.assertFalse(limits.can_fallback_model(error))
        model = summary_model._build_summary_llm("gpt-5.5")
        auth_response = httpx.Response(401, request=response.request)
        for error in (RateLimitError("limit", response=response, body={"code": "insufficient_quota"}),
                      AuthenticationError("invalid", response=auth_response, body={"code": "invalid_api_key"}),
                      RuntimeError("invalid_json_schema")):
            with self.subTest(error=type(error).__name__), patch.object(summary_model, "_build_summary_llm") as fallback:
                model.client = Mock()
                model.client.with_raw_response.create.side_effect = error
                with self.assertRaises(RuntimeError):
                    summary_model._invoke(model, "source", "single", 1)
                model.client.with_raw_response.create.assert_called_once()
                fallback.assert_not_called()

    def test_checkpoint_namespace_distinguishes_provider_and_model(self):
        settings = SummarySettings()
        first = settings.checkpoint_stage("map", ["source"], "auto", model_name="gpt-5.4-mini")
        self.assertNotEqual(first, settings.checkpoint_stage("map", ["source"], "auto", model_name="gpt-5.5"))
        with patch.object(cfg, "LLM_PROVIDER", "legacy"):
            self.assertNotEqual(first, settings.checkpoint_stage("map", ["source"], "auto", model_name="gpt-5.4-mini"))

    def test_followup_endpoint_uses_its_own_model_instead_of_dropdown(self):
        from api import chat
        with patch.object(chat, "generate_followup_questions", new_callable=AsyncMock) as generate:
            generate.return_value = ["First?", "Second?"]
            result = asyncio.run(chat.chat_followups(chat.FollowupRequest(
                user_message="hello", assistant_answer="answer", model="gpt-5.5")))
        self.assertEqual(generate.call_args.kwargs["model_name"], cfg.FOLLOWUP_MODEL)
        self.assertEqual(len(result["suggestions"]), 2)

    def test_interrupted_stream_preserves_partial_text_for_each_user(self):
        from api import chat

        class Interrupted:
            def stream(self, *args, **kwargs):
                yield "messages", (AIMessageChunk(content="Partial answer"), {"langgraph_node": "chatbot"})
                raise RuntimeError("429 rate_limit_exceeded")

        for user in ("user-a", "user-b"):
            with self.subTest(user=user), patch.object(chat, "save_chat_message") as save:
                events = list(chat._chat_event_generator(Interrupted(), "shared-thread", user, "hello", "gpt-5.4-mini", {}))
                self.assertIn("Partial answer", save.call_args.args[2])
                self.assertEqual(save.call_args.kwargs["user_id"], user)
                self.assertIn('"done": true', events[-1])

    def test_model_selector_is_rendered_from_config(self):
        from fastapi.testclient import TestClient
        from app import app
        with TestClient(app) as browser:
            html = browser.get("/").text
        for model in cfg.MODEL_OPTIONS:
            self.assertIn(f'<option value="{model}"', html)
        self.assertNotIn("gpt-oss", html)
        self.assertIn(f'data-default-model="{cfg.DEFAULT_MODEL}"', html)


if __name__ == "__main__":
    unittest.main()

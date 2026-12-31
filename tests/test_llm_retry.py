"""Exercise SDK retry budgets and application effects with in-memory HTTP only."""

import asyncio
import json
import os
import unittest
from unittest.mock import AsyncMock, patch

import httpx2
from langchain_core.messages import HumanMessage
from openai import APIConnectionError, APIStatusError, DefaultAsyncHttpxClient, DefaultHttpxClient

import config as cfg
from services.documents import summary_model
from services.llm.client import build_chat_model


def failure(status, code="server_error", **headers):
    return httpx2.Response(status, headers=headers, json={
        "error": {"message": "Offline fixture error", "type": code, "code": code},
    })


def completion(content="complete"):
    return httpx2.Response(200, json={
        "id": "offline", "object": "chat.completion", "created": 0, "model": cfg.CHAT_MODEL,
        "choices": [{"index": 0, "finish_reason": "stop", "message": {
            "role": "assistant", "content": content,
        }}],
        "usage": {"prompt_tokens": 10, "completion_tokens": 2, "total_tokens": 12},
    })


class BrokenStream(httpx2.SyncByteStream):
    def __iter__(self):
        event = {
            "id": "offline", "object": "chat.completion.chunk", "created": 0, "model": cfg.CHAT_MODEL,
            "choices": [{"index": 0, "delta": {"role": "assistant", "content": "Partial answer"},
                         "finish_reason": None}],
        }
        yield ("data: " + json.dumps(event) + "\n\n").encode()
        raise httpx2.ReadError("Offline stream interruption")


class SDKRetryTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.dict(os.environ, {"OPENAI_API_KEY": "offline-test-key"}))
        self.sleep = self.enterContext(patch("openai._base_client.time.sleep"))
        self.assertEqual(cfg.LLM_MAX_RETRIES, 2)

    def client(self, handler, **kwargs):
        client = DefaultHttpxClient(transport=httpx2.MockTransport(handler))
        self.addCleanup(client.close)
        return build_chat_model(http_client=client, **kwargs)

    def test_retryable_statuses_stop_after_one_attempt_and_two_retries(self):
        for status in (408, 409, 429, 500, 503):
            with self.subTest(status=status):
                calls = []

                def handle(request):
                    calls.append(request)
                    return failure(status)

                self.sleep.reset_mock()
                with self.assertRaises(APIStatusError):
                    self.client(handle).invoke("hello")
                self.assertEqual(len(calls), 3)
                self.assertEqual(self.sleep.call_count, 2)

    def test_connection_and_timeout_errors_use_the_same_finite_budget(self):
        for error in (httpx2.ConnectError, httpx2.ReadTimeout):
            with self.subTest(error=error.__name__):
                calls = []

                def handle(request):
                    calls.append(request)
                    raise error("Offline connection failure", request=request)

                with self.assertRaises(APIConnectionError):
                    self.client(handle).invoke("hello")
                self.assertEqual(len(calls), 3)

    def test_non_retryable_statuses_send_once(self):
        for status in (400, 401, 403, 404, 422):
            with self.subTest(status=status):
                calls = []

                def handle(request):
                    calls.append(request)
                    return failure(status)

                self.sleep.reset_mock()
                with self.assertRaises(APIStatusError):
                    self.client(handle).invoke("hello")
                self.assertEqual(len(calls), 1)
                self.sleep.assert_not_called()

    def test_sdk_recovers_from_a_transient_failure(self):
        calls = []

        def handle(request):
            calls.append(request)
            return failure(503) if len(calls) == 1 else completion()

        result = self.client(handle).invoke("hello")
        self.assertEqual(result.content, "complete")
        self.assertEqual(len(calls), 2)

    def test_server_can_stop_retries(self):
        calls = []

        def handle(request):
            calls.append(request)
            return failure(429, **{"x-should-retry": "false"})

        with self.assertRaises(APIStatusError):
            self.client(handle).invoke("hello")
        self.assertEqual(len(calls), 1)
        self.sleep.assert_not_called()

    def test_async_sdk_retries_are_finite_and_can_recover(self):
        async def run(recover):
            calls = []

            async def handle(request):
                calls.append(request)
                return completion() if recover and len(calls) == 3 else failure(429)

            async with DefaultAsyncHttpxClient(transport=httpx2.MockTransport(handle)) as client:
                model = build_chat_model(http_async_client=client)
                try:
                    with patch("openai._base_client.anyio.sleep", new_callable=AsyncMock) as sleep:
                        if recover:
                            self.assertEqual((await model.ainvoke("hello")).content, "complete")
                        else:
                            with self.assertRaises(APIStatusError):
                                await model.ainvoke("hello")
                        self.assertEqual(sleep.call_count, 2)
                finally:
                    model.root_client.close()
            self.assertEqual(len(calls), 3)

        asyncio.run(run(False))
        asyncio.run(run(True))

    def test_quota_is_retried_by_sdk_then_stops_without_model_fallback(self):
        for code in ("insufficient_quota", "credit_balance_exhausted", "project_spend_limit_exceeded"):
            with self.subTest(code=code):
                models = []

                def handle(request):
                    models.append(json.loads(request.content)["model"])
                    return failure(429, code)

                model = self.client(handle, model_name="gpt-5.5")
                with patch.object(summary_model, "_build_summary_llm") as fallback, \
                        self.assertRaisesRegex(RuntimeError, "quota or billing"):
                    summary_model._invoke(model, "source", "single", 1)
                self.assertEqual(models, ["gpt-5.5"] * 3)
                fallback.assert_not_called()

    def test_summary_downgrades_only_after_each_sdk_budget_finishes(self):
        for all_fail in (False, True):
            with self.subTest(all_fail=all_fail):
                models = []

                def handle(request):
                    payload = json.loads(request.content)
                    name = payload["model"]
                    models.append(name)
                    self.assertEqual(payload["max_completion_tokens"], 1024)
                    return failure(503) if all_fail or name != cfg.CHAT_MODEL else completion()

                def fallback(name, max_tokens=None):
                    return self.client(handle, model_name=name, max_tokens=max_tokens)

                model = self.client(handle, model_name="gpt-5.5", max_tokens=1024)
                with patch.dict(os.environ, {"SUMMARIZATION_FALLBACK_MODELS": "gpt-5.4,gpt-5.4-mini"}), \
                        patch.object(summary_model, "_build_summary_llm", side_effect=fallback):
                    if all_fail:
                        with self.assertRaises(RuntimeError):
                            summary_model._invoke(model, "source", "map", 1)
                    else:
                        self.assertEqual(summary_model._invoke(model, "source", "map", 1), "complete")
                self.assertEqual(models, ["gpt-5.5"] * 3 + ["gpt-5.4"] * 3 + [cfg.CHAT_MODEL] * (3 if all_fail else 1))

    def test_broken_stream_is_not_replayed_and_partial_is_saved_for_each_user(self):
        from api import chat
        calls = []

        def handle(request):
            calls.append(request)
            return httpx2.Response(200, headers={"content-type": "text/event-stream"}, stream=BrokenStream())

        model = self.client(handle, streaming=True)

        class StreamingAgent:
            def stream(self, *args, **kwargs):
                for chunk in model.stream([HumanMessage("hello")]):
                    yield "messages", (chunk, {"langgraph_node": "chatbot"})

        for index, user in enumerate(("user-a", "user-b"), start=1):
            with self.subTest(user=user), patch.object(chat, "save_chat_message") as save:
                events = list(chat._chat_event_generator(StreamingAgent(), "shared-thread", user, "hello", cfg.CHAT_MODEL, {}))
                self.assertEqual(len(calls), index)
                self.assertEqual(save.call_args.args[2].count("Partial answer"), 1)
                self.assertEqual(save.call_args.kwargs["user_id"], user)
                self.assertIn('"done": true', events[-1])
        self.sleep.assert_not_called()

    def test_memory_mutation_runs_once_after_sdk_retry(self):
        from services.accounts import personalization_memory as memory
        for user in ("user-a", "user-b"):
            with self.subTest(user=user):
                calls = []

                def handle(request):
                    calls.append(request)
                    if len(calls) == 1:
                        return failure(503)
                    return completion(json.dumps({
                        "actions": [{"action": "add", "memory_id": "", "version": 1, "new_memory": "fact"}],
                        "note": "done",
                    }))

                with patch.object(memory, "get_user_memories", return_value={"memories": []}), \
                        patch.object(memory, "save_memory_entry", return_value={"memory": "fact"}) as save, \
                        patch.object(memory, "summarize_user_memories", return_value={"summary": "fact", "count": 1, "memories": []}):
                    result = memory.apply_llm_memory_instruction(user, "remember fact", llm=self.client(handle))
                self.assertEqual(len(calls), 2)
                save.assert_called_once_with("", "fact", user_id=user)
                self.assertEqual(len(result["applied_actions"]), 1)


if __name__ == "__main__":
    unittest.main()

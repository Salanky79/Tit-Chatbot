"""Input budgets, model output capacity and accepting provider text unchanged."""

import os
os.environ["LANGSMITH_TRACING"] = "false"
os.environ["LANGCHAIN_TRACING_V2"] = "false"

from dataclasses import replace
import hashlib
import json
import unittest
from unittest.mock import Mock, patch

from langchain_core.documents import Document
from langchain_core.messages import AIMessage

import config as cfg
from services.documents import summarization as summary, summary_model
from tests.test_summary_pipeline import MemoryStore
from utils.token_utils import estimate_prompt_tokens


class RecordingModel:
    model_name = "synthetic"

    def __init__(self, state, max_tokens=None):
        self.state, self.max_tokens = state, max_tokens

    def bind(self, max_tokens):
        return RecordingModel(self.state, max_tokens)

    def invoke(self, messages):
        prompt = messages[1].content
        stage = "final" if prompt.startswith("Synthesize") else "map" if prompt.startswith("Extract") else "single"
        self.state["calls"].append((stage, self.max_tokens))
        reason = "length" if stage in self.state.get("truncated", ()) else "stop"
        return AIMessage(content=self.state.get("text", "valid evidence") if reason == "stop" else "unfinished heading\n-",
                         response_metadata={"finish_reason": reason},
                         usage_metadata={"input_tokens": 100, "output_tokens": 20, "total_tokens": 120})


class SummaryTokenBudgetTests(unittest.TestCase):
    def settings(self):
        return summary.SummarySettings(input_tokens=1100, reduce_tokens=2000, workers=1, stagger_seconds=0,
            framing_tokens=32)

    def test_default_stage_budgets_leave_positive_source_space(self):
        settings = summary.SummarySettings.from_env()
        self.assertEqual((settings.input_tokens, settings.reduce_tokens), (7500, 7500))
        for stage, total, template in (
            ("single", settings.input_tokens, summary.SINGLE_SUMMARY_PROMPT),
            ("map", settings.input_tokens, summary.MAP_GROUP_PROMPT),
            ("reduce:1", settings.reduce_tokens, summary.REDUCE_PROMPT),
            ("final", settings.reduce_tokens, summary.FINAL_REDUCE_PROMPT),
        ):
            with self.subTest(stage=stage):
                space = summary.text_budget(total, template, "Vietnamese", framing_tokens=settings.framing_tokens)
                prompt = template.format(language=" in Vietnamese", documents="")
                overhead = estimate_prompt_tokens(summary_model.summary_system_prompt("Vietnamese") + prompt)
                self.assertGreater(space, 0)
                self.assertEqual(space + overhead + settings.framing_tokens, total)

    def test_summary_models_use_low_reasoning_and_published_capacity(self):
        with patch.object(summary_model, "build_chat_model") as build:
            summary_model._build_summary_llm("gpt-5.4-mini")
            self.assertEqual(build.call_args.kwargs["reasoning_effort"], "low")
            self.assertEqual(build.call_args.kwargs["max_tokens"], 128000)
            summary_model._build_summary_llm("gpt-5.4", max_tokens=1024)
            self.assertEqual(build.call_args.kwargs["max_tokens"], 1024)

    @staticmethod
    def completion(text="complete"):
        return {
            "id": "synthetic-completion", "model": "gpt-5.4-mini",
            "choices": [{"index": 0, "message": {"role": "assistant", "content": text}, "finish_reason": "stop"}],
            "usage": {"prompt_tokens": 30, "completion_tokens": 10, "total_tokens": 40},
        }

    def fallback_transport(self, cap=None):
        from types import SimpleNamespace
        import httpx
        from openai import NotFoundError
        primary_client, fallback_client = Mock(), Mock()
        primary_client.with_raw_response.create.side_effect = NotFoundError(
            "model unavailable", response=httpx.Response(404, request=httpx.Request("POST", "https://api.openai.com/v1/chat/completions")),
            body={"code": "model_not_found"},
        )
        fallback_client.with_raw_response.create.return_value = SimpleNamespace(parse=lambda: self.completion(), headers={})
        real_build = summary_model._build_summary_llm
        with patch.dict(os.environ, {"OPENAI_API_KEY": "offline-test-key", "SUMMARIZATION_FALLBACK_MODELS": "gpt-5.4-mini"}):
            primary = real_build("gpt-5.5", max_tokens=cap)
            primary.client = primary_client

            def fallback_model(name, **kwargs):
                model = real_build(name, **kwargs)
                model.client = fallback_client
                return model

            with patch.object(summary_model, "_build_summary_llm", side_effect=fallback_model), self.assertLogs(summary_model.logger, level="WARNING"):
                self.assertEqual(summary_model._invoke(primary, "source", "single", 1), "complete")
        return primary_client, fallback_client

    def test_summary_and_fallback_transport_use_each_models_capacity(self):
        for client in self.fallback_transport():
            client.with_raw_response.create.assert_called_once()
            request = client.with_raw_response.create.call_args.kwargs
            self.assertNotIn("max_tokens", request)
            self.assertEqual(request["max_completion_tokens"], 128000)

    def test_supported_summary_models_request_their_published_maximum(self):
        with patch.dict(os.environ, {"OPENAI_API_KEY": "offline-test-key"}):
            for name in cfg.MODEL_OPTIONS:
                with self.subTest(model=name):
                    model = summary_model._build_summary_llm(name)
                    self.assertEqual(model._default_params["max_completion_tokens"], 128000)
                    self.assertNotIn("max_tokens", model._default_params)

    def test_rag_evidence_keeps_its_explicit_output_reservation_and_limit(self):
        cap = cfg.RAG_EVIDENCE_OUTPUT_TOKENS
        self.assertEqual(cap, 1024)
        with patch.dict(os.environ, {"OPENAI_API_KEY": "offline-test-key"}):
            model = summary_model._build_summary_llm("gpt-5.4-mini", max_tokens=cap)
        self.assertEqual(model._default_params["max_completion_tokens"], cap)
        self.assertEqual(summary.text_budget(7500, summary.MAP_GROUP_PROMPT, "auto", cap),
                         summary.text_budget(7500, summary.MAP_GROUP_PROMPT, "auto") - cap)

    def test_rag_fallback_keeps_its_explicit_cap_instead_of_model_capacity(self):
        for client in self.fallback_transport(cap=1024):
            request = client.with_raw_response.create.call_args.kwargs
            self.assertEqual(request["max_completion_tokens"], 1024)
            self.assertNotIn("max_tokens", request)

    def test_pipeline_transport_uses_model_capacity_for_every_stage(self):
        from types import SimpleNamespace
        client = Mock()
        stages = []

        def complete(**request):
            self.assertNotIn("max_tokens", request)
            self.assertEqual(request["max_completion_tokens"], 128000)
            prompt = request["messages"][1]["content"]
            stage = ("final" if prompt.startswith("Synthesize") else "map" if prompt.startswith("Extract")
                     else "reduce" if prompt.startswith("Combine") else "single")
            stages.append(stage)
            return SimpleNamespace(parse=lambda: self.completion("fact " * 80), headers={})

        client.with_raw_response.create.side_effect = complete
        with patch.dict(os.environ, {"OPENAI_API_KEY": "offline-test-key", "SUMMARIZATION_FALLBACK_MODELS": ""}):
            llm = summary_model._build_summary_llm("gpt-5.4-mini")
            llm.client = client
            settings = summary.SummarySettings(input_tokens=1100, reduce_tokens=1350,
                                               workers=1, stagger_seconds=0, framing_tokens=32)
            for source in ("short source", "x" * 30000):
                result = summary._execute_map_reduce([Document(page_content=source)], llm, settings, "English", None)
                self.assertEqual(result.status, "completed")
        self.assertEqual(set(stages), {"single", "map", "reduce", "final"})

    def test_long_completed_output_is_preserved_in_final_cache(self):
        text = "A complete evidence-based summary. " * 2000
        state = {"calls": [], "text": text}
        store = MemoryStore()
        with patch.object(summary.SummaryJobStore, "open", return_value=store):
            result = summary.summarize_documents([Document(page_content="source")], RecordingModel(state),
                                                job_context={"document_id": "test"})
        self.assertEqual(result.status, "completed")
        self.assertEqual(result.text, text.strip())
        self.assertEqual(store.final_summary, text.strip())
        self.assertEqual(state["calls"], [("single", None)])

    def test_length_is_only_logged_and_does_not_retry_or_reject_text(self):
        state = {"calls": [], "truncated": {"single"}}
        with self.assertLogs(summary_model.logger, level="INFO") as logs:
            result = summary_model._invoke(RecordingModel(state), "source", "single", 1)
        self.assertEqual(result, "unfinished heading\n-")
        self.assertEqual(state["calls"], [("single", None)])
        self.assertTrue(any("finish_reason=length" in line and "output_cap=None" in line for line in logs.output))
        self.assertFalse(any("unfinished heading" in line for line in logs.output))

    def test_single_length_text_is_committed_as_the_result(self):
        state = {"calls": [], "truncated": {"single"}}
        store = MemoryStore()
        with patch.object(summary.SummaryJobStore, "open", return_value=store):
            result = summary.summarize_documents([Document(page_content="short source")], RecordingModel(state),
                                                job_context={"document_id": "test"}, target_language="English")
        self.assertEqual(result.status, "completed")
        self.assertEqual(result.text, "unfinished heading\n-")
        self.assertEqual(store.final_summary, result.text)
        self.assertEqual(state["calls"], [("single", None)])
        self.assertFalse(store.results)

    def test_map_length_text_is_saved_as_a_checkpoint(self):
        state = {"calls": [], "truncated": {"map"}}
        store = MemoryStore()
        result = summary._execute_map_reduce([Document(page_content="source " * 350)], RecordingModel(state),
                                            self.settings(), "English", store)
        self.assertEqual(result.status, "completed")
        self.assertTrue(store.get_results("map"))
        self.assertTrue(all(text == "unfinished heading\n-" for text in store.get_results("map").values()))
        self.assertIsNone(store.final_summary)

    def test_final_length_text_is_cached_without_continuation(self):
        state = {"calls": [], "truncated": {"final"}}
        store = MemoryStore()
        docs = [Document(page_content="source " * 350)]
        with patch.object(summary.SummaryJobStore, "open", return_value=store), \
                patch.object(summary.SummarySettings, "from_env", return_value=self.settings()):
            first = summary.summarize_documents(docs, RecordingModel(state), target_language="English",
                                                job_context={"document_id": "test"})
            self.assertEqual(first.status, "completed")
            self.assertEqual(first.text, "unfinished heading\n-")
            self.assertEqual(store.final_summary, first.text)
            self.assertEqual(sum(stage == "final" for stage, _ in state["calls"]), 1)
            state["calls"] = []
            cached = summary.summarize_documents(docs, RecordingModel(state), target_language="English",
                                                 job_context={"document_id": "test"})
        self.assertEqual(cached, first)
        self.assertTrue(store.get_results("map"))
        self.assertFalse(state["calls"])

    def test_checkpoint_plan_changes_do_not_reuse_old_group_indices(self):
        store = MemoryStore()
        store.results["map"] = {0: "legacy truncated checkpoint"}
        settings = self.settings()
        with patch.object(summary, "_invoke", return_value="new evidence") as invoke:
            def run(prompts, plan=settings):
                return summary._invoke_groups_parallel(prompts, "map", object(), "auto", settings=plan, job_store=store)
            self.assertEqual(run(["first", "second"]), ["new evidence", "new evidence"])
            self.assertEqual(invoke.call_count, 2)
            invoke.reset_mock()
            run(["first", "second"])
            invoke.assert_not_called()
            run(["different first", "second"])
            self.assertEqual(invoke.call_count, 2)
            invoke.reset_mock()
            run(["first", "second"], replace(settings, input_tokens=1200))
            self.assertEqual(invoke.call_count, 2)
        self.assertEqual(store.results["map"][0], "legacy truncated checkpoint")

    def test_old_output_capped_checkpoint_namespace_is_not_reused(self):
        settings = self.settings()
        prompts = ["first", "second"]
        old_signature = {
            "prompts": prompts, "system": summary_model.summary_system_prompt("English"),
            "input_tokens": settings.input_tokens, "reduce_tokens": settings.reduce_tokens,
            "output_tokens": 200, "framing_tokens": settings.framing_tokens,
            "reasoning_effort": cfg.SUMMARY_REASONING_EFFORT,
        }
        digest = hashlib.sha256(json.dumps(old_signature, ensure_ascii=False, sort_keys=True).encode()).hexdigest()[:24]
        old_stage = f"map@{digest}"
        store = MemoryStore()
        store.results[old_stage] = {0: "old capped result"}
        with patch.object(summary, "_invoke", return_value="new evidence") as invoke:
            result = summary._invoke_groups_parallel(prompts, "map", object(), "English",
                                                     settings=settings, job_store=store)
        self.assertEqual(result, ["new evidence", "new evidence"])
        self.assertEqual(invoke.call_count, 2)
        self.assertEqual(store.results[old_stage], {0: "old capped result"})

    def test_provider_default_checkpoints_are_not_reused_after_capacity_change(self):
        settings = self.settings()
        prompts = ["first", "second"]
        old_signature = {
            "output_policy": "provider-default-v1", "stage": "map", "prompts": prompts,
            "system": summary_model.summary_system_prompt("English"),
            "input_tokens": settings.input_tokens, "reduce_tokens": settings.reduce_tokens,
            "framing_tokens": settings.framing_tokens, "reasoning_effort": cfg.SUMMARY_REASONING_EFFORT,
        }
        old_digest = hashlib.sha256(json.dumps(old_signature, ensure_ascii=False, sort_keys=True).encode()).hexdigest()[:24]
        store = MemoryStore()
        old_stage = f"map@{old_digest}"
        store.results[old_stage] = {0: "old provider-default text"}
        with patch.object(summary, "_invoke", return_value="new evidence") as invoke:
            first = summary._invoke_groups_parallel(prompts, "map", object(), "English", settings=settings, job_store=store)
            self.assertEqual(first, ["new evidence", "new evidence"])
            self.assertEqual(invoke.call_count, 2)
            invoke.reset_mock()
            with patch.dict(cfg.SUMMARY_MODEL_MAX_COMPLETION_TOKENS, {"gpt-5.4-mini": 32768}):
                summary._invoke_groups_parallel(prompts, "map", object(), "English", settings=settings, job_store=store)
            self.assertEqual(invoke.call_count, 2)
        self.assertEqual(store.results[old_stage], {0: "old provider-default text"})


if __name__ == "__main__":
    unittest.main()

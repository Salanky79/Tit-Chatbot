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

    def test_gpt_oss_summary_models_use_low_reasoning_without_changing_other_families(self):
        with patch.object(summary_model, "ChatGroq") as build:
            summary_model._build_groq_llm("openai/gpt-oss-20b")
            self.assertEqual(build.call_args.kwargs["reasoning_effort"], "low")
            self.assertNotIn("max_tokens", build.call_args.kwargs)
            self.assertEqual(build.call_args.kwargs["model_kwargs"], {"max_completion_tokens": 65536})
            summary_model._build_groq_llm("another-model")
            self.assertNotIn("reasoning_effort", build.call_args.kwargs)
            self.assertNotIn("max_tokens", build.call_args.kwargs)
            self.assertNotIn("model_kwargs", build.call_args.kwargs)

    def test_summary_and_fallback_transport_use_each_models_capacity(self):
        response = {
            "id": "synthetic-completion", "model": "openai/gpt-oss-20b",
            "choices": [{"index": 0, "message": {"role": "assistant", "content": "complete"},
                         "finish_reason": "length"}],
            "usage": {"prompt_tokens": 30, "completion_tokens": 10, "total_tokens": 40},
        }
        primary_client = Mock()
        fallback_client = Mock()
        primary_client.create.side_effect = RuntimeError("daily token quota reached")
        fallback_client.create.return_value = response
        real_build = summary_model._build_groq_llm
        with patch.dict(os.environ, {"GROQ_API_KEY": "synthetic-test-key", "SUMMARIZATION_FALLBACK_MODELS": "qwen/qwen3.8-27b"}):
            primary = real_build("openai/gpt-oss-20b")
            primary.client = primary_client

            def fallback_model(name, **kwargs):
                model = real_build(name, **kwargs)
                model.client = fallback_client
                return model

            with patch.object(summary_model, "_build_groq_llm", side_effect=fallback_model), \
                    self.assertLogs(summary_model.logger, level="WARNING"):
                self.assertEqual(summary_model._invoke(primary, "source", "single", 1), "complete")
        for client, capacity in ((primary_client, 65536), (fallback_client, 16384)):
            client.create.assert_called_once()
            request = client.create.call_args.kwargs
            self.assertNotIn("max_tokens", request)
            self.assertEqual(request["max_completion_tokens"], capacity)

    def test_supported_summary_models_request_their_published_maximum(self):
        with patch.dict(os.environ, {"GROQ_API_KEY": "synthetic-test-key"}):
            for name, capacity in (("openai/gpt-oss-20b", 65536), ("openai/gpt-oss-120b", 65536),
                                   ("qwen/qwen3.8-27b", 16384)):
                with self.subTest(model=name):
                    model = summary_model._build_groq_llm(name)
                    self.assertEqual(model._default_params["max_completion_tokens"], capacity)
                    self.assertNotIn("max_tokens", model._default_params)

    def test_rag_evidence_keeps_its_explicit_output_reservation_and_limit(self):
        self.assertEqual(cfg.RAG_EVIDENCE_OUTPUT_TOKENS, 1024)
        cap = cfg.RAG_EVIDENCE_OUTPUT_TOKENS
        with patch.dict(os.environ, {"GROQ_API_KEY": "synthetic-test-key"}):
            model = summary_model._build_groq_llm("openai/gpt-oss-20b", max_tokens=cap)
        self.assertEqual(model._default_params["max_tokens"], cap)
        self.assertNotIn("max_completion_tokens", model._default_params)
        self.assertEqual(
            summary.text_budget(7500, summary.MAP_GROUP_PROMPT, "auto", cap),
            summary.text_budget(7500, summary.MAP_GROUP_PROMPT, "auto") - cap,
        )

    def test_rag_fallback_keeps_its_explicit_cap_instead_of_model_capacity(self):
        primary_client, fallback_client = Mock(), Mock()
        primary_client.create.side_effect = RuntimeError("daily token quota reached")
        fallback_client.create.return_value = {
            "id": "evidence", "model": "qwen/qwen3.8-27b",
            "choices": [{"index": 0, "message": {"role": "assistant", "content": "evidence"}, "finish_reason": "stop"}],
            "usage": {"prompt_tokens": 30, "completion_tokens": 10, "total_tokens": 40},
        }
        real_build = summary_model._build_groq_llm
        with patch.dict(os.environ, {"GROQ_API_KEY": "synthetic-test-key", "SUMMARIZATION_FALLBACK_MODELS": "qwen/qwen3.8-27b"}):
            primary = real_build("openai/gpt-oss-20b", max_tokens=1024)
            primary.client = primary_client

            def build_fallback(name, **kwargs):
                model = real_build(name, **kwargs)
                model.client = fallback_client
                return model

            with patch.object(summary_model, "_build_groq_llm", side_effect=build_fallback), self.assertLogs(summary_model.logger, level="WARNING"):
                self.assertEqual(summary_model._invoke(primary, "source", "rag-evidence:1", 1), "evidence")
        for client in (primary_client, fallback_client):
            self.assertEqual(client.create.call_args.kwargs["max_tokens"], 1024)
            self.assertNotIn("max_completion_tokens", client.create.call_args.kwargs)

    def test_pipeline_transport_uses_model_capacity_for_every_stage(self):
        client = Mock()
        stages = []

        def complete(**request):
            self.assertNotIn("max_tokens", request)
            self.assertEqual(request["max_completion_tokens"], 65536)
            prompt = request["messages"][1]["content"]
            stage = ("final" if prompt.startswith("Synthesize") else "map" if prompt.startswith("Extract")
                     else "reduce" if prompt.startswith("Combine") else "single")
            stages.append(stage)
            return {
                "id": "synthetic-completion", "model": "openai/gpt-oss-20b",
                "choices": [{"index": 0, "message": {"role": "assistant", "content": "fact " * 80},
                             "finish_reason": "stop"}],
                "usage": {"prompt_tokens": 100, "completion_tokens": 80, "total_tokens": 180},
            }

        client.create.side_effect = complete
        with patch.dict(os.environ, {"GROQ_API_KEY": "synthetic-test-key", "SUMMARIZATION_FALLBACK_MODELS": ""}):
            llm = summary_model._build_groq_llm("openai/gpt-oss-20b")
            llm.client = client
            settings = summary.SummarySettings(input_tokens=1100, reduce_tokens=1350,
                                               workers=1, stagger_seconds=0, framing_tokens=32)
            for source in ("short source", "x" * 30000):
                result = summary._execute_map_reduce([Document(page_content=source)], llm,
                                                     settings, "English", None)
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
            with patch.dict(cfg.SUMMARY_MODEL_MAX_COMPLETION_TOKENS, {"openai/gpt-oss-20b": 32768}):
                summary._invoke_groups_parallel(prompts, "map", object(), "English", settings=settings, job_store=store)
            self.assertEqual(invoke.call_count, 2)
        self.assertEqual(store.results[old_stage], {0: "old provider-default text"})


if __name__ == "__main__":
    unittest.main()

"""Stage output caps, truncation handling and checkpoint isolation by exact plan."""

import os
os.environ["LANGSMITH_TRACING"] = "false"
os.environ["LANGCHAIN_TRACING_V2"] = "false"

from dataclasses import replace
import unittest
from unittest.mock import patch

from langchain_core.documents import Document
from langchain_core.messages import AIMessage

import config as cfg
from services.documents import summarization as summary, summary_model
from tests.test_summary_pipeline import MemoryStore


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
        return AIMessage(content="valid evidence" if reason == "stop" else "unfinished heading\n-",
                         response_metadata={"finish_reason": reason},
                         usage_metadata={"input_tokens": 100, "output_tokens": 20, "total_tokens": 120})


class SummaryTokenBudgetTests(unittest.TestCase):
    def settings(self):
        return summary.SummarySettings(input_tokens=1100, reduce_tokens=2000, workers=1, stagger_seconds=0,
            map_output_tokens=200, reduce_output_tokens=300, final_output_tokens=500, framing_tokens=32)

    def test_default_stage_budgets_leave_positive_source_space(self):
        settings = summary.SummarySettings.from_env()
        self.assertEqual((settings.map_output_tokens, settings.reduce_output_tokens, settings.final_output_tokens),
                         (1024, 1536, 4096))
        for stage, total, template in (
            ("single", settings.input_tokens, summary.SINGLE_SUMMARY_PROMPT),
            ("map", settings.input_tokens, summary.MAP_GROUP_PROMPT),
            ("reduce:1", settings.reduce_tokens, summary.REDUCE_PROMPT),
            ("final", settings.reduce_tokens, summary.FINAL_REDUCE_PROMPT),
        ):
            space = summary.text_budget(total, template, "Vietnamese", settings.output_tokens(stage), settings.framing_tokens)
            self.assertGreater(space, 0)
            self.assertLess(space + settings.output_tokens(stage), total)

    def test_gpt_oss_summary_models_use_low_reasoning_without_changing_other_families(self):
        with patch.object(summary_model, "ChatGroq") as build:
            summary_model._build_groq_llm("openai/gpt-oss-20b", max_tokens=1024)
            self.assertEqual(build.call_args.kwargs["reasoning_effort"], "low")
            self.assertEqual(build.call_args.kwargs["max_tokens"], 1024)
            summary_model._build_groq_llm("another-model", max_tokens=1536)
            self.assertNotIn("reasoning_effort", build.call_args.kwargs)

    def test_length_is_logged_and_rejected_even_with_nonempty_content(self):
        state = {"calls": [], "truncated": {"single"}}
        with self.assertLogs(summary_model.logger, level="INFO") as logs:
            with self.assertRaises(summary_model.SummaryOutputLimitError):
                summary_model._invoke(RecordingModel(state, 500), "source", "single", 1)
        self.assertTrue(any("finish_reason=length" in line and "output_cap=500" in line for line in logs.output))
        self.assertFalse(any("unfinished heading" in line for line in logs.output))

    def test_single_length_returns_partial_and_does_not_commit_final(self):
        state = {"calls": [], "truncated": {"single"}}
        store = MemoryStore()
        with patch.object(summary.SummaryJobStore, "open", return_value=store):
            result = summary.summarize_documents([Document(page_content="short source")], RecordingModel(state),
                                                job_context={"document_id": "test"}, target_language="English")
        self.assertEqual(result.status, "partial")
        self.assertIn("output length limit", result.text)
        self.assertNotIn("Daily token quota", result.text)
        self.assertNotIn("unfinished heading", result.text)
        self.assertIsNone(store.final_summary)
        self.assertFalse(store.results)

    def test_map_length_is_not_saved_as_a_checkpoint(self):
        state = {"calls": [], "truncated": {"map"}}
        store = MemoryStore()
        result = summary._execute_map_reduce([Document(page_content="source " * 350)], RecordingModel(state),
                                            self.settings(), "English", store)
        self.assertEqual(result.status, "partial")
        self.assertFalse(store.results)
        self.assertIsNone(store.final_summary)

    def test_final_length_keeps_good_maps_and_resume_only_calls_final(self):
        state = {"calls": [], "truncated": {"final"}}
        store = MemoryStore()
        docs = [Document(page_content="source " * 350)]
        first = summary._execute_map_reduce(docs, RecordingModel(state), self.settings(), "English", store)
        self.assertEqual(first.status, "partial")
        self.assertTrue(store.get_results("map"))
        self.assertIsNone(store.final_summary)
        self.assertTrue(all(cap == 200 for stage, cap in state["calls"] if stage == "map"))
        state.update(calls=[], truncated=set())
        result = summary._execute_map_reduce(docs, RecordingModel(state), self.settings(), "English", store)
        self.assertEqual(result.status, "completed")
        self.assertEqual(state["calls"], [("final", 500)])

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
            run(["first", "second"], replace(settings, map_output_tokens=250))
            self.assertEqual(invoke.call_count, 2)
        self.assertEqual(store.results["map"][0], "legacy truncated checkpoint")


if __name__ == "__main__":
    unittest.main()

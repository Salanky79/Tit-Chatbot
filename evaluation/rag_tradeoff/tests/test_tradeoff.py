from __future__ import annotations

from copy import deepcopy
import json
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from langchain_core.documents import Document
from services.documents import rag
from tests.rag_support import MemoryRagStore

from evaluation.rag_tradeoff.corpus import load_corpus, retrieval_metrics, validate_questions
from evaluation.rag_tradeoff.instrumentation import (
    CallRecorder, RetrievalTrace, known_usage, load_prices, price_call, total_cost,
)
from evaluation.rag_tradeoff.pipelines import index_pipeline, scoped_chunks
from evaluation.rag_tradeoff.report import paired_misses, summarize, write_report
from evaluation.rag_tradeoff.runner import existing_run, fingerprint, main, measure_case, run_queries


class CorpusTests(unittest.TestCase):
    def test_pinned_real_corpus_and_disjoint_splits(self):
        manifest, cases, texts = load_corpus()
        self.assertEqual(len(manifest["documents"]), 3)
        self.assertEqual(len(cases), 40)
        self.assertEqual(sum(c["split"] == "calibration" for c in cases), 10)
        self.assertEqual(sum(c["split"] == "test" for c in cases), 30)
        self.assertEqual(sum(not c["answerable"] for c in cases), 5)
        self.assertTrue(all("Copyright" in text for text in texts.values()))

    def test_changed_source_or_evidence_fails(self):
        _, cases, texts = load_corpus()
        cases = deepcopy(cases)
        cases[0]["evidence"][0]["start"] += 1
        with self.assertRaisesRegex(ValueError, "Invalid evidence"):
            validate_questions(cases, texts)

    def test_partial_anchor_is_not_full_recall_but_adjacent_chunks_cover_it(self):
        case = {"evidence": [{"document_id": "d", "start": 10, "end": 30}]}
        def doc(start, length, doc_id="d"):
            return Document(page_content="x" * length, metadata={"document_id": doc_id, "start_index": start})
        self.assertEqual(retrieval_metrics(case, [doc(10, 10)])["evidence_recall"], 0)
        self.assertEqual(retrieval_metrics(case, [doc(10, 10), doc(20, 10)])["evidence_recall"], 1)
        self.assertEqual(retrieval_metrics(case, [doc(10, 10), doc(21, 10)])["evidence_recall"], 0)
        self.assertEqual(retrieval_metrics(case, [doc(10, 30, "other")])["document_recall"], 0)

    def test_unanswerable_is_not_scored_as_perfect_recall(self):
        metric = retrieval_metrics({"evidence": []}, [])
        self.assertIsNone(metric["evidence_recall"])
        self.assertTrue(metric["empty_retrieval"])


class PipelineTests(unittest.TestCase):
    def test_a_surfaces_evidence_hidden_by_partial_summary_match_in_b(self):
        store = MemoryRagStore()
        store.seed(document_id="broad", summary_score=0.9, chunk_scores=[0.7])
        store.seed(document_id="detail", summary_score=0.1, chunk_scores=[0.95])
        original = rag.get_vectorstore
        a_trace, b_trace = RetrievalTrace(), RetrievalTrace()
        with a_trace.observe(rag, store):
            a, _ = scoped_chunks(rag, "q", "thread", "user", {"broad", "detail"})
        with b_trace.observe(rag, store):
            b, _ = rag.search_rag("q", "thread", "user")
        self.assertEqual({d.metadata["document_id"] for d in a}, {"broad", "detail"})
        self.assertEqual({d.metadata["document_id"] for d in b}, {"broad"})
        self.assertEqual(a_trace.summary_rows, 0)
        self.assertEqual(b_trace.summary_rows, 2)
        self.assertEqual(b_trace.chunk_rows, 1)
        self.assertFalse(b_trace.result()["fallback"])
        self.assertIs(rag.get_vectorstore, original)

    def test_b_records_empty_selection_fallback_and_second_pass(self):
        for summary_score, chunk_score, expected in ((0.1, 0.9, 1), (0.9, 0.1, 2)):
            store = MemoryRagStore()
            store.seed(document_id="one", summary_score=summary_score, chunk_scores=[chunk_score])
            if expected == 2:
                store.seed(document_id="two", summary_score=0.1, chunk_scores=[0.9])
            trace = RetrievalTrace()
            with trace.observe(rag, store):
                docs, _ = rag.search_rag("q", "thread", "user")
            self.assertTrue(docs)
            self.assertTrue(trace.result()["fallback"])
            self.assertEqual(trace.result()["chunk_scan_passes"], expected)

    def test_two_users_same_chat_keep_personal_uploads_isolated(self):
        store = MemoryRagStore()
        store.seed(document_id="an", thread_id="shared", user_id="an")
        store.seed(document_id="binh", thread_id="shared", user_id="binh")
        for user in ("an", "binh"):
            with patch.object(rag, "get_vectorstore", return_value=store):
                a, _ = scoped_chunks(rag, "q", "shared", user, {"an", "binh"})
                b, _ = rag.search_rag("q", "shared", user)
            self.assertEqual({d.metadata["user_id"] for d in a}, {user})
            self.assertEqual({d.metadata["user_id"] for d in b}, {user})

    def test_scope_order_and_project_scope_match_production(self):
        store = MemoryRagStore()
        store.seed(document_id="personal", thread_id="older", user_id="an")
        store.seed(document_id="project", thread_id="shared", user_id="binh", project_id="p")
        with patch.object(rag, "get_vectorstore", return_value=store):
            docs, cross = scoped_chunks(rag, "q", "newer", "an", {"personal", "project"})
            self.assertTrue(cross)
            self.assertEqual([d.metadata["document_id"] for d in docs], ["personal"])
            for user in ("an", "binh"):
                docs, _ = scoped_chunks(rag, "q", "shared", user, {"personal", "project"}, project_id="p")
                self.assertEqual([d.metadata["document_id"] for d in docs], ["project"])
            docs, _ = scoped_chunks(rag, "q", "newer", "an", {"personal", "project"}, project_id="p", current_chat_only=True)
            self.assertEqual(docs, [])

    def test_a_index_never_summarizes_and_has_no_summary_records(self):
        store = MemoryRagStore()
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            (root / "doc.txt").write_text("Real text content " * 100, encoding="utf-8")
            with patch.object(rag, "summarize_documents", side_effect=AssertionError("A must not summarize")):
                result = index_pipeline(rag, store, [{"document_id": "d", "filename": "doc.txt"}],
                                        root, "thread", "A", CallRecorder())
        self.assertEqual(result["ready_ids"], ["d"])
        self.assertEqual(result["calls"], [])
        self.assertTrue(all(meta["record_type"] == "chunk" for meta in store._collection.get()["metadatas"]))

    def test_probe_restores_getter_and_cosine_after_failure(self):
        getter, score = rag.get_vectorstore, rag.cosine_score
        with self.assertRaises(RuntimeError):
            with RetrievalTrace().observe(rag, MemoryRagStore()):
                raise RuntimeError("probe failure")
        self.assertIs(rag.get_vectorstore, getter)
        self.assertIs(rag.cosine_score, score)

    def test_judge_receives_final_context_and_is_separate_from_pipeline(self):
        store = MemoryRagStore()
        store.seed(thread_id="thread", user_id="", chunks=["raw passage"])
        case = {"case_id": "x", "split": "test", "question_type": "detail", "question": "q",
                "answerable": True, "reference_answer": "ref", "required_points": ["fact"],
                "evidence": [{"document_id": "doc", "start": 0, "end": 3}]}
        recorder = CallRecorder()
        with patch.object(rag, "prepare_rag_context", return_value="condensed evidence"), \
                patch("evaluation.rag_tradeoff.runner.judge_answer", return_value={"correctness": 1}) as judge:
            row = measure_case("B", case, 0, False, rag, store, {"doc"}, "thread", "end-to-end",
                "fake", SimpleNamespace(invoke=lambda messages: SimpleNamespace(content="answer")),
                object(), recorder)
        self.assertEqual(row["status"], "ok")
        self.assertEqual(judge.call_args.args[2], "condensed evidence")
        self.assertIn("judge_ms", row["timing"])


class CostTests(unittest.TestCase):
    def test_raw_provider_usage_is_recorded_before_parsing_and_patch_restored(self):
        from langchain_core.messages import AIMessage
        from langchain_core.outputs import ChatGeneration, ChatResult
        from langchain_openai import ChatOpenAI

        result = ChatResult(generations=[ChatGeneration(message=AIMessage(content="ok",
            usage_metadata={"input_tokens": 100, "output_tokens": 20, "total_tokens": 120}))])
        recorder = CallRecorder({"models": {"m": {"input_per_million_usd": 2, "output_per_million_usd": 4}}})
        recorder.stage = "index:B:d"
        client = ChatOpenAI(model="m", api_key="test-only-not-a-real-key")
        # Call the exact patched boundary without network or LangSmith invocation.
        with patch.object(ChatOpenAI, "_generate", return_value=result) as original:
            with recorder.record_openai():
                client._generate([])
            self.assertIs(ChatOpenAI._generate, original)
        self.assertEqual(recorder.calls[0]["usage"]["total_tokens"], 120)
        self.assertAlmostEqual(recorder.calls[0]["cost_usd"], 0.00028)
        self.assertEqual(recorder.calls[0]["stage"], "index:B:d")
        with patch.object(ChatOpenAI, "_generate", side_effect=RuntimeError("failed")):
            with recorder.record_openai(), self.assertRaises(RuntimeError):
                client._generate([])
        self.assertIsNone(recorder.calls[1]["cost_usd"])
        self.assertEqual(recorder.calls[1]["status"], "error")

    def test_missing_usage_or_price_is_unknown(self):
        self.assertIsNone(known_usage(SimpleNamespace()))
        self.assertIsNone(known_usage(SimpleNamespace(usage_metadata={"input_tokens": 12})))
        usage = known_usage(SimpleNamespace(usage_metadata={"input_tokens": 100, "output_tokens": 20}))
        self.assertEqual(usage["total_tokens"], 120)
        self.assertIsNone(price_call("m", usage, {}))
        table = {"models": {"m": {"input_per_million_usd": 2, "output_per_million_usd": 4}}}
        self.assertAlmostEqual(price_call("m", usage, table), 0.00028)
        self.assertEqual(total_cost([]), 0)
        self.assertIsNone(total_cost([{"cost_usd": None}]))

    def test_invalid_prices_rejected(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "prices.json"
            path.write_text(json.dumps({"source": "test", "as_of": "2026-12-11",
                "models": {"m": {"input_per_million_usd": -1, "output_per_million_usd": 2}}}))
            with self.assertRaises(ValueError):
                load_prices(path)


def row(variant="A", **overrides):
    value = {"variant": variant, "split": "test", "case_id": "x", "repeat": 0,
             "warmup": False, "status": "ok", "answerable": True, "question": "<script>alert(1)</script>",
             "metrics": {"document_recall": 1, "evidence_recall": 1, "all_evidence": True,
                         "anchor_chunk_precision": 1, "empty_retrieval": False},
             "trace": RetrievalTrace().result(), "timing": {"retrieval_ms": 10, "pipeline_ms": 10},
             "calls": []}
    value.update(overrides)
    return value


class ReportTests(unittest.TestCase):
    def test_interrupted_run_still_exports_durable_partial_report(self):
        manifest, cases, _ = load_corpus()
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            index, query = root / "index", root / "query"
            index.mkdir()
            query.mkdir()
            metadata = {"status": "completed", "demo": False, "manifest": manifest,
                "settings": fingerprint(), "thread_id": "thread", "prices": {},
                "indexes": {v: {"ready_ids": ["d"], "calls": [], "elapsed_ms": 0} for v in ("A", "B")}}
            (index / "run_metadata.json").write_text(json.dumps(metadata))
            with patch.object(rag, "get_embeddings", return_value=object()), \
                    patch("evaluation.rag_tradeoff.runner.new_run", return_value=query), \
                    patch("evaluation.rag_tradeoff.runner.make_store", return_value=object()), \
                    patch("evaluation.rag_tradeoff.runner.measure_case", side_effect=[row(), KeyboardInterrupt()]):
                with self.assertRaises(KeyboardInterrupt):
                    run_queries(index, CallRecorder(), limit=1, repeats=1, warmup=0)
            self.assertTrue((query / "report.html").exists())
            self.assertTrue((query / "summary.csv").exists())
            self.assertEqual(len((query / "results.jsonl").read_text().splitlines()), 1)
            self.assertEqual(json.loads((query / "run_metadata.json").read_text())["status"], "failed")

    def test_aggregation_excludes_warmup_and_keeps_errors_and_unknowns(self):
        calls = [{"stage": "query:A:x", "cost_usd": None, "usage": None, "status": "error"}]
        rows = [row(), row(warmup=True), row(status="error", calls=calls)]
        summary = summarize(rows, {})[0]
        self.assertEqual(summary["attempts"], 2)
        self.assertEqual(summary["errors"], 1)
        self.assertIsNone(summary["query_provider_cost_usd"])
        self.assertIsNone(summary["correctness"])

    def test_report_written_and_source_html_escaped(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp)
            (path / "run_metadata.json").write_text(json.dumps({"run_id": "demo", "demo": True,
                "status": "completed", "mode": "retrieval"}))
            (path / "results.jsonl").write_text(json.dumps(row()) + "\n", encoding="utf-8")
            write_report(path)
            page = (path / "report.html").read_text(encoding="utf-8")
            self.assertIn("DEMO", page)
            self.assertNotIn("<script>alert(1)</script>", page)
            self.assertIn("&lt;script&gt;", page)
            for name in ("summary.csv", "summary.json", "report.html"):
                self.assertTrue((path / name).is_file())

    def test_misses_pair_same_case_repeat_and_ignore_failed_or_warmup(self):
        a = row()
        b = row("B", metrics={"evidence_recall": 0.5})
        self.assertEqual(len(paired_misses([a, b])), 1)
        b["repeat"] = 1
        self.assertEqual(paired_misses([a, b]), [])


class CliTests(unittest.TestCase):
    def test_paid_paths_require_explicit_flag_before_model_setup(self):
        with patch("evaluation.rag_tradeoff.runner.build_indexes") as build:
            with self.assertRaises(SystemExit):
                main(["index"])
            build.assert_not_called()
        with self.assertRaises(SystemExit):
            main(["run", "--index-run", "index-placeholder", "--mode", "end-to-end"])

    def test_run_names_cannot_escape_results(self):
        for value in ("../production", "..", "D:\\Tit-Chatbot\\chroma_db_hf"):
            with self.assertRaises(ValueError):
                existing_run(value)


if __name__ == "__main__":
    unittest.main()

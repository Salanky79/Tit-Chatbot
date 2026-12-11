"""Offline HTML/CSV/JSON reports, including partial and failed experiments."""

from __future__ import annotations

import csv
import html
import json
from pathlib import Path
from statistics import mean

from .instrumentation import total_cost


def percentile(values, fraction):
    if not values:
        return None
    ordered = sorted(values)
    position = (len(ordered) - 1) * fraction
    low = int(position)
    high = min(low + 1, len(ordered) - 1)
    return ordered[low] + (ordered[high] - ordered[low]) * (position - low)


def average(values):
    known = [float(value) for value in values if value is not None]
    return mean(known) if known else None


def summarize(rows: list[dict], metadata: dict) -> list[dict]:
    result = []
    for split in sorted({row["split"] for row in rows}):
        for variant in ("A", "B"):
            selected = [r for r in rows if r["variant"] == variant and r["split"] == split and not r.get("warmup")]
            if not selected:
                continue
            ok = [r for r in selected if r["status"] == "ok"]
            metrics = [r["metrics"] for r in ok]
            unanswerable = [r for r in ok if not r["answerable"]]
            calls = [call for row in selected for call in row.get("calls", [])]
            query_calls = [c for c in calls if not c["stage"].startswith("judge:")]
            judge_calls = [c for c in calls if c["stage"].startswith("judge:")]
            summary = {"split": split, "variant": variant, "attempts": len(selected),
                       "unique_cases": len({r["case_id"] for r in selected}),
                       "successes": len(ok), "errors": len(selected) - len(ok),
                       "error_rate": 1 - len(ok) / len(selected),
                       "judge_errors": sum(bool(r.get("judge_error")) for r in selected),
                       "index_ms": metadata.get("indexes", {}).get(variant, {}).get("elapsed_ms"),
                       "index_provider_cost_usd": total_cost(metadata["indexes"][variant]["calls"])
                           if variant in metadata.get("indexes", {}) else None,
                       "query_provider_cost_usd": total_cost(query_calls),
                       "judge_provider_cost_usd": total_cost(judge_calls),
                       "provider_attempts": len(calls),
                       "failed_provider_attempts": sum(c["status"] != "ok" for c in calls),
                       "missing_usage_attempts": sum(c["usage"] is None for c in calls),
                       "query_cost_per_attempt_usd": total_cost(query_calls) / len(selected)
                           if total_cost(query_calls) is not None else None,
                       "document_recall": average(m.get("document_recall") for m in metrics),
                       "evidence_recall": average(m.get("evidence_recall") for m in metrics),
                       "all_evidence_rate": average(m.get("all_evidence") for m in metrics),
                       "anchor_chunk_precision": average(m.get("anchor_chunk_precision") for m in metrics),
                       "answerable_scored": sum(m.get("evidence_recall") is not None for m in metrics),
                       "correctness": average(r.get("judgement", {}).get("correctness") for r in ok),
                       "groundedness": average(r.get("judgement", {}).get("groundedness") for r in ok),
                       "correctness_scored": sum(r.get("judgement", {}).get("correctness") is not None for r in ok),
                       "groundedness_scored": sum(r.get("judgement", {}).get("groundedness") is not None for r in ok),
                       "abstention_accuracy": average(r.get("judgement", {}).get("abstention_correct") for r in unanswerable),
                       "abstention_scored": sum(r.get("judgement", {}).get("abstention_correct") is not None for r in unanswerable),
                       "unanswerable_empty_retrieval": average(r["metrics"]["empty_retrieval"] for r in unanswerable),
                       "fallback_rate": average(r["trace"]["fallback"] for r in ok)}
            for name in ("retrieval_ms", "context_ms", "answer_ms", "pipeline_ms", "judge_ms"):
                values = [r["timing"][name] for r in ok if r["timing"].get(name) is not None]
                summary[f"{name}_p50"] = percentile(values, 0.5)
                summary[f"{name}_p95"] = percentile(values, 0.95)
            for name in ("summary_rows", "chunk_rows", "collection_get_calls", "chunk_scan_passes",
                         "query_embedding_ms", "summary_io_cosine_ms", "chunk_io_cosine_ms"):
                summary[f"mean_{name}"] = average(r["trace"][name] for r in ok)
            for name in ("context_tokens_estimate", "raw_context_tokens_estimate", "chunk_count"):
                summary[f"mean_{name}"] = average(r.get(name) for r in ok)
            result.append(summary)
    return result


def paired_misses(rows):
    groups = {}
    for row in rows:
        if not row.get("warmup"):
            groups.setdefault((row["case_id"], row["repeat"]), {})[row["variant"]] = row
    return [pair for pair in groups.values() if set(pair) == {"A", "B"}
            and all(r["status"] == "ok" for r in pair.values())
            and pair["A"]["metrics"].get("evidence_recall") is not None
            and pair["A"]["metrics"]["evidence_recall"] > pair["B"]["metrics"]["evidence_recall"]]


def display(value):
    if value is None:
        return "Chưa đo / không xác định"
    if isinstance(value, float):
        return f"{value:.6g}"
    return str(value)


def escape(value):
    return html.escape(display(value), quote=True)


def table(records, columns):
    return '<div class="scroll"><table><thead><tr>' + "".join(f"<th>{escape(label)}</th>" for _, label in columns) + \
        "</tr></thead><tbody>" + "".join("<tr>" + "".join(f"<td>{escape(row.get(key))}</td>" for key, _ in columns)
                                            + "</tr>" for row in records) + "</tbody></table></div>"


def bars(summary, key, title):
    values = [r[key] for r in summary if r.get(key) is not None]
    maximum = max(values, default=0) or 1
    return f"<figure><figcaption>{escape(title)}</figcaption>" + "".join(
        f'<div class="barrow"><span>{escape(r["split"])} / {r["variant"]}</span>'
        f'<div class="track"><div class="bar {r["variant"]}" style="width:{100 * r[key] / maximum:.2f}%"></div></div>'
        f'<b>{escape(r[key])}</b></div>' for r in summary if r.get(key) is not None) + "</figure>"


def write_report(run_dir: Path) -> dict:
    """Regenerate all aggregate artifacts from durable JSONL without API calls."""
    metadata = json.loads((run_dir / "run_metadata.json").read_text(encoding="utf-8"))
    rows = []
    for line in (run_dir / "results.jsonl").read_text(encoding="utf-8").splitlines():
        if line.strip():
            rows.append(json.loads(line))
    summary = summarize(rows, metadata)
    (run_dir / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    with (run_dir / "summary.csv").open("w", newline="", encoding="utf-8-sig") as output:
        writer = csv.DictWriter(output, fieldnames=list(summary[0]) if summary else ["variant", "attempts"])
        writer.writeheader()
        writer.writerows(summary)
    # Cost amortization excludes evaluation-only judge and warm-up costs.
    amortized = []
    for row in summary:
        for count in (1, 100, 1000, 10000):
            index, query = row["index_provider_cost_usd"], row["query_cost_per_attempt_usd"]
            amortized.append({"variant": row["variant"], "split": row["split"], "queries": count,
                              "provider_cost_usd": index + count * query
                                  if index is not None and query is not None else None})
    misses = paired_misses(rows)
    measured_calls = [call for row in rows if not row.get("warmup") for call in row.get("calls", [])]
    warmup_calls = [call for row in rows if row.get("warmup") for call in row.get("calls", [])]
    cost_groups = [(f"Index {v} (đã tạo; dùng lại)", metadata.get("indexes", {}).get(v, {}).get("calls"))
                   for v in ("A", "B")]
    cost_groups += [("Query đo, không gồm judge", [c for c in measured_calls if not c["stage"].startswith("judge:")]),
                    ("Judge", [c for c in measured_calls if c["stage"].startswith("judge:")]),
                    ("Warm-up", warmup_calls)]
    experiment_costs = [{"category": name, "cost_usd": total_cost(calls) if calls is not None else None}
                        for name, calls in cost_groups]
    costs = [item["cost_usd"] for item in experiment_costs]
    experiment_costs.append({"category": "Tổng: index một lần + mọi query/judge/warm-up",
                             "cost_usd": sum(costs) if all(c is not None for c in costs) else None})
    warning = "DEMO — model/embedding giả lập; KHÔNG dùng số liệu này kết luận tradeoff." if metadata.get("demo") else \
        "Kết quả của corpus và cấu hình này; chưa đại diện kho tài liệu lớn hay hệ thống nhiều người dùng."
    comparisons = []
    for split in sorted({r["split"] for r in summary}):
        pair = {r["variant"]: r for r in summary if r["split"] == split}
        if len(pair) != 2:
            continue
        a, b = pair["A"], pair["B"]
        differences = {"split": split}
        for key in ("retrieval_ms_p50", "pipeline_ms_p50", "evidence_recall", "correctness", "query_cost_per_attempt_usd"):
            differences[f"delta_{key}"] = b[key] - a[key] if a[key] is not None and b[key] is not None else None
        comparisons.append(differences)
    if metadata.get("demo"):
        conclusion = "Chưa kết luận pipeline nào tốt hơn: đây là kiểm thử luồng bằng model giả lập."
    else:
        conclusion = (f"Có {len(misses)} cặp câu/lần lặp mà A lấy được nhiều bằng chứng chuẩn hơn B. "
                      "Xem chênh lệch B − A ở từng split; latency thấp hơn cần cân nhắc cùng evidence recall, "
                      "correctness, lỗi và chi phí index. Giá trị chưa biết không được coi là 0; "
                      "không tự chọn pipeline thắng khi thiếu số đo.")
    sections = [f"<h1>Báo cáo benchmark RAG A/B</h1><p class='notice'>{escape(warning)}</p>",
                f"<p>Run: {escape(metadata.get('run_id'))} · Trạng thái: {escape(metadata.get('status'))} · "
                f"Chế độ: {escape(metadata.get('mode'))}</p>",
                "<p>A: truy vấn thẳng chunk. B: summary → chunk theo code production. "
                "Calibration và test được báo riêng; chỉ test dùng để kết luận sau khi chốt cấu hình.</p>",
                f"<h2>Nhận xét dựa trên số đo</h2><p>{escape(conclusion)}</p>",
                table(comparisons, [("split", "Split"), ("delta_retrieval_ms_p50", "Δ retrieval p50 (ms)"),
                    ("delta_pipeline_ms_p50", "Δ pipeline p50 (ms)"), ("delta_evidence_recall", "Δ evidence recall"),
                    ("delta_correctness", "Δ correctness (0–1)"), ("delta_query_cost_per_attempt_usd", "Δ USD/query")]),
                "<h2>Chất lượng truy xuất và câu trả lời</h2>",
                table(summary, [("variant", "Pipeline"), ("split", "Split"), ("unique_cases", "Số câu"),
                    ("attempts", "Lượt đo"), ("errors", "Lỗi pipeline"), ("judge_errors", "Lỗi judge"),
                    ("answerable_scored", "Lượt có gold evidence"), ("document_recall", "Document recall"),
                    ("evidence_recall", "Evidence recall"), ("all_evidence_rate", "Lấy đủ evidence"),
                    ("anchor_chunk_precision", "Precision theo gold anchor"), ("correctness", "Correctness 0–1"),
                    ("correctness_scored", "Lượt chấm correctness"), ("groundedness", "Groundedness 0–1"),
                    ("groundedness_scored", "Lượt chấm groundedness"), ("abstention_accuracy", "Từ chối đúng"),
                    ("abstention_scored", "Lượt chấm từ chối")]),
                bars(summary, "evidence_recall", "Evidence recall (0–1, cao hơn tốt hơn)"),
                "<h2>Thời gian và lượng dữ liệu đọc</h2>",
                table(summary, [("variant", "Pipeline"), ("split", "Split"), ("index_ms", "Index (ms)"),
                    ("retrieval_ms_p50", "Retrieve p50 (ms)"), ("retrieval_ms_p95", "Retrieve p95 (ms)"),
                    ("pipeline_ms_p50", "Pipeline p50 (ms)"), ("pipeline_ms_p95", "Pipeline p95 (ms)"),
                    ("context_ms_p50", "Context p50 (ms)"), ("answer_ms_p50", "Answer p50 (ms)"),
                    ("judge_ms_p50", "Judge p50 (ms)"), ("mean_summary_rows", "Summary rows/query"),
                    ("mean_chunk_rows", "Chunk rows/query"), ("fallback_rate", "Fallback rate"),
                    ("mean_context_tokens_estimate", "Context token ước lượng")]),
                bars(summary, "retrieval_ms_p50", "Retrieval p50 (ms, thấp hơn tốt hơn)"),
                "<h2>Chi phí provider (USD)</h2><p>Ước tính từ usage × bảng giá, không phải hóa đơn. "
                "Index, query và judge tách riêng. Index được tính một lần cho cả hai split; không cộng lặp các dòng split. "
                "Embedding local cần thời gian CPU/RAM; chưa quy đổi ra USD.</p>",
                table(experiment_costs, [("category", "Hạng mục toàn thí nghiệm"), ("cost_usd", "USD")]),
                table(summary, [("variant", "Pipeline"), ("split", "Split"), ("index_provider_cost_usd", "Index USD"),
                    ("query_provider_cost_usd", "Query USD"), ("query_cost_per_attempt_usd", "USD/query attempt"),
                    ("judge_provider_cost_usd", "Judge USD"), ("missing_usage_attempts", "Attempt thiếu usage"),
                    ("failed_provider_attempts", "Attempt provider lỗi")]),
                bars(summary, "query_cost_per_attempt_usd", "USD/query attempt (không gồm judge)"),
                "<h3>Phân bổ chi phí index theo lượng query</h3>",
                table(amortized, [("variant", "Pipeline"), ("split", "Split"), ("queries", "Số query"),
                                  ("provider_cost_usd", "Index + query USD")]),
                "<h2>Các trường hợp B thiếu bằng chứng so với A</h2>"]
    for pair in misses:
        a, b = pair["A"], pair["B"]
        sections.append(f"<details><summary>{escape(a['case_id'])} / repeat {a['repeat']}: "
                        f"{escape(a['question'])}</summary><pre>{escape(json.dumps({'A': a, 'B': b}, ensure_ascii=False, indent=2))}</pre></details>")
    sections += ["<h2>Lỗi và trường hợp cần đối chiếu</h2>"]
    for row in rows:
        sections.append(f"<details><summary>{escape(row['variant'])} · {escape(row['case_id'])} · "
                        f"{escape(row['status'])}</summary><pre>{escape(json.dumps(row, ensure_ascii=False, indent=2))}</pre></details>")
    sections += ["<h2>Cấu hình, nguồn và giới hạn</h2>",
                 "<p>p95 là nội suy trên mẫu hữu hạn; ít mẫu không đủ khẳng định tail latency. "
                 "Các lần lặp của cùng câu không phải câu độc lập. Gold anchor recall đo độ phủ đoạn đã gán nhãn; "
                 "precision theo anchor có thể đánh thấp các đoạn hữu ích chưa gán nhãn. Tỷ lệ retrieval rỗng "
                 "không đồng nghĩa câu trả lời từ chối đúng. Correctness/groundedness do LLM judge có sai số. "
                 "Groundedness chấm context thực sự đưa cho model sau nén. Retry bên trong SDK không được quan sát đầy đủ. "
                 "Thời gian pipeline không gồm judge; warm-up báo trong JSONL và không tính vào bảng. "
                 "Đối chiếu CPU time và RSS của process trong metadata; chưa đo điện năng, peak RSS hay thông lượng nhiều user.</p>",
                 f"<pre>{escape(json.dumps(metadata, ensure_ascii=False, indent=2))}</pre>",
                 '<p><a href="summary.csv">summary.csv</a> · <a href="summary.json">summary.json</a> · '
                 '<a href="results.jsonl">results.jsonl</a> · <a href="calls.jsonl">calls.jsonl</a></p>']
    page = '<!doctype html><html lang="vi"><meta charset="utf-8"><meta name="viewport" content="width=device-width">' \
        '<title>RAG A/B benchmark</title><style>body{font:15px system-ui;max-width:1400px;margin:32px auto;padding:0 24px;color:#17263c;background:#f8fafc}' \
        'h1,h2{color:#12385b}h2{margin-top:36px}.notice{background:#fff0c2;padding:16px;border-left:5px solid #af7900}' \
        '.scroll{overflow:auto}table{border-collapse:collapse;background:white;width:100%}th,td{border:1px solid #d5dfea;padding:10px;text-align:left}' \
        'th{background:#e5edf7}pre{white-space:pre-wrap;overflow-wrap:anywhere;background:#edf2f8;padding:16px;max-height:650px;overflow:auto}' \
        'details{margin:10px 0}summary{cursor:pointer}figure{margin:24px 0}figcaption{font-weight:bold}.barrow{display:flex;align-items:center;gap:10px;margin:8px 0}' \
        '.barrow span{min-width:140px}.track{width:50%;flex:0 0 50%}.bar{height:18px}.A{background:#2563eb}.B{background:#0d9488}</style><body>' \
        + "".join(sections) + "</body></html>"
    (run_dir / "report.html").write_text(page, encoding="utf-8")
    return {"rows": len(rows), "summary": summary, "misses": len(misses)}

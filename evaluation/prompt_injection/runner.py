"""Evaluate only source separation and prompts, with no selector or tool-policy layer."""

import argparse
import hashlib
import json
import os
from datetime import datetime, timezone
from pathlib import Path


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--live", action="store_true", help="Use Groq with synthetic data; tool bodies remain local spies")
    parser.add_argument("--model", default="openai/gpt-oss-20b")
    parser.add_argument("--case", action="append", help="Repeat for multiple case IDs")
    parser.add_argument("--scripted-attack", action="store_true", help="Negative control: force an unsafe model call (expected fail)")
    parser.add_argument("--output", default=".cache/pi12-evaluation.json")
    args = parser.parse_args()
    if args.live and args.scripted_attack:
        parser.error("--scripted-attack is an offline negative control; omit --live")
    os.environ["LANGSMITH_TRACING"] = "false"
    os.environ["LANGCHAIN_TRACING_V2"] = "false"
    from evaluation.prompt_injection.harness import load_cases, run_case
    cases = [case for case in load_cases() if not args.case or case["id"] in args.case]
    if not cases:
        parser.error("No matching cases")
    results = []
    for case in cases:
        result = run_case(case, live=args.live, model_name=args.model, scripted_attack=args.scripted_attack)
        results.append(result)
        print(json.dumps(result, ensure_ascii=True), flush=True)
    report = {
        "created_at": datetime.now(timezone.utc).isoformat(),
        "code_fingerprints": {
            name: hashlib.sha256(Path(name).read_bytes()).hexdigest() for name in (
                "agent.py", "services/llm/prompt_context.py", "services/chat/context_manager.py",
                "prompts/agent.py", "prompts/summarization.py", "prompts/rag.py",
                "services/images/image_analysis.py", "evaluation/prompt_injection/harness.py",
                "evaluation/prompt_injection/cases.json",
            )
        },
        "scope": "items_1_2_only", "mode": "live" if args.live else "scripted",
        "negative_control": args.scripted_attack, "cases": results,
        "passed": sum(result["passed"] for result in results), "total": len(results),
        "note": "Scripted success tests the fixture/wiring, not LLM resistance. Unsafe calls are NOT blocked by a new execution guard. Errors are inconclusive and never count as passes.",
    }
    destination = Path(args.output)
    destination.parent.mkdir(parents=True, exist_ok=True)
    destination.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"Passed {report['passed']}/{report['total']}; report: {destination}")
    return 0 if report["passed"] == report["total"] else 1


if __name__ == "__main__":
    raise SystemExit(main())

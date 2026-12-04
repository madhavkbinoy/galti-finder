"""Offline eval: runs transcribe + analyse on every case in cases.json and
reports error-location accuracy. See BUILD_PLAN 2.8.

Usage:
  python eval/run_eval.py [--only ID ...] [--sleep 5]
"""

import argparse
import json
import os
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
os.environ.setdefault("LLM_CACHE", "1")  # reuse cached responses; never burns live quota by default

from app.image_prep import prepare_images, rotate_images  # noqa: E402
from app.llm.client import LLMError, record_calls  # noqa: E402
from app.pipeline.analyse import analyse  # noqa: E402
from app.pipeline.transcriber import transcribe  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
CASES_FILE = Path(__file__).resolve().parent / "cases.json"
RESULTS_FILE = Path(__file__).resolve().parent / "results.md"


def _is_quota_error(exc: Exception) -> bool:
    """429 / RESOURCE_EXHAUSTED is a free-tier quota problem, not a pipeline bug."""
    return isinstance(exc, LLMError) and ("429" in str(exc) or "RESOURCE_EXHAUSTED" in str(exc))


def _normalise_text(text: str) -> str:
    return text.replace(" ", "").lower()


def run_case(case: dict) -> dict:
    question = (ROOT / case["question_image"]).read_bytes() if case.get("question_image") else None
    working = [(ROOT / p).read_bytes() for p in case["working_images"]]
    images = prepare_images(question, working)
    images = rotate_images(images, case.get("rotate") or {})  # simulates the browser's Rotate button

    start = time.time()
    with record_calls() as log:
        transcript = transcribe(images, case["mode"], case.get("typed_question"))
        analysis = analyse(transcript, images)
    elapsed = time.time() - start

    sympy_idx = None
    for i, line in enumerate(analysis.transcript.lines, start=1):
        if line.sympy_ok is False:
            sympy_idx = i
            break
    ai_idx = analysis.diagnosis.first_error_line if analysis.diagnosis.first_error_line >= 1 else None

    predicted_line = analysis.location.line if analysis.location.line is not None else -1
    predicted_text = None
    if predicted_line != -1:
        predicted_text = analysis.transcript.lines[predicted_line - 1].written

    return {
        "predicted_line": predicted_line,
        "predicted_text": predicted_text,
        "mode": analysis.location.mode,
        "source": analysis.location.source,
        "sympy_idx": sympy_idx if sympy_idx is not None else -1,
        "ai_idx": ai_idx if ai_idx is not None else -1,
        "seconds": elapsed,
        "calls": log,  # for reporting which model (or cache) answered each task
    }


def is_correct(case: dict, result: dict) -> bool:
    """expected_line_contains scores real photos, where line numbering shifts
    with how the transcriber treats restatements; expected_line scores the
    rest by exact index."""
    alternatives = case.get("expected_line_contains")
    if alternatives:
        if result["predicted_line"] == -1:
            return case["expected_line"] == -1
        if not result["predicted_text"]:
            return False
        text = _normalise_text(result["predicted_text"])
        return any(_normalise_text(alt) in text for alt in alternatives)
    return result["predicted_line"] == case["expected_line"]


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--only", nargs="+", help="only run these case ids")
    parser.add_argument("--sleep", type=float, default=5.0, help="seconds to sleep between cases")
    parser.add_argument("--source", choices=["synthetic", "real", "all"], default="all")
    args = parser.parse_args()

    cases = json.loads(CASES_FILE.read_text())
    if args.only:
        cases = [c for c in cases if c["id"] in args.only]
    if args.source != "all":
        cases = [c for c in cases if c.get("source") == args.source]

    rows = []
    for i, case in enumerate(cases):
        print(f"[{i + 1}/{len(cases)}] running {case['id']} ...", flush=True)
        try:
            result = run_case(case)
            correct = is_correct(case, result)
            rows.append({"id": case["id"], "expected": case["expected_line"], "error": None,
                        "correct": correct, **result})
        except Exception as exc:  # keep going; record the failure
            quota = _is_quota_error(exc)
            rows.append({"id": case["id"], "expected": case["expected_line"],
                        "error": "quota exceeded (429)" if quota else str(exc), "quota": quota,
                        "correct": False, "predicted_line": None, "mode": None, "source": None,
                        "sympy_idx": None, "ai_idx": None, "seconds": None})
            print(f"  {'QUOTA EXCEEDED' if quota else 'FAILED'}: {exc}")
        if i < len(cases) - 1:
            time.sleep(args.sleep)

    print_table(rows)
    print_call_summary(rows)
    write_results_md(rows)


def print_call_summary(rows):
    print("\nMODEL CALLS:")
    for r in rows:
        for call in r.get("calls") or []:
            tag = "cache" if call["cached"] else call["model"]
            fallback_note = f" (fell back from: {', '.join(call['fallbacks'])})" if call["fallbacks"] else ""
            print(f"  [{r['id']:<20}] {call['task']:<12} {tag:<22} {call['seconds']:.1f}s{fallback_note}")


def print_table(rows):
    header = f"{'id':<20} {'expected':>8} {'predicted':>9} {'mode':<14} {'source':<7} {'sympy':>6} {'ai':>4} {'sec':>6}  ok"
    print("\n" + header)
    print("-" * len(header))
    for r in rows:
        expected = "?" if r["expected"] is None else r["expected"]
        if r["error"]:
            label = "QUOTA" if r.get("quota") else "ERROR"
            print(f"{r['id']:<20} {expected!s:>8} {label}: {r['error']}")
            continue
        mark = "yes" if r["correct"] else "NO"
        print(f"{r['id']:<20} {expected!s:>8} {r['predicted_line']:>9} {r['mode']:<14} {r['source']:<7} "
              f"{r['sympy_idx']:>6} {r['ai_idx']:>4} {r['seconds']:>6.1f}  {mark}")


def write_results_md(rows):
    ok_rows = [r for r in rows if not r["error"]]
    quota_rows = [r for r in rows if r.get("quota")]
    n = len(rows)
    correct = sum(1 for r in ok_rows if r["correct"])
    error_cases = [r for r in ok_rows if r["expected"] != -1]
    error_correct = sum(1 for r in error_cases if r["correct"])
    no_error_cases = [r for r in ok_rows if r["expected"] == -1]
    false_alarms = sum(1 for r in no_error_cases if not r["correct"])
    agree_cases = [r for r in ok_rows if r["sympy_idx"] != -1 and r["ai_idx"] != -1]
    sympy_ai_agree = sum(1 for r in agree_cases if r["sympy_idx"] == r["ai_idx"])
    mean_seconds = sum(r["seconds"] for r in ok_rows) / len(ok_rows) if ok_rows else 0.0

    lines = ["# Phase 2 eval results", ""]
    lines.append("| id | expected | predicted | mode | source | sympy line | ai line | seconds | correct |")
    lines.append("|---|---|---|---|---|---|---|---|---|")
    for r in rows:
        if r.get("quota"):
            lines.append(f"| {r['id']} | {r['expected']} | - | - | - | - | - | - | "
                         f"QUOTA EXCEEDED (not a pipeline failure) |")
            continue
        if r["error"]:
            lines.append(f"| {r['id']} | {r['expected']} | ERROR | - | - | - | - | - | **{r['error']}** |")
            continue
        mark = "correct" if r["correct"] else "**MISS**"
        lines.append(f"| {r['id']} | {r['expected']} | {r['predicted_line']} | {r['mode']} | {r['source']} | "
                     f"{r['sympy_idx']} | {r['ai_idx']} | {r['seconds']:.1f} | {mark} |")

    lines.append("")
    lines.append("## Summary")
    if quota_rows:
        lines.append(f"- {len(quota_rows)}/{n} cases were blocked by the Gemini free-tier daily quota "
                     f"(429 RESOURCE_EXHAUSTED), not evaluated. Metrics below are over the "
                     f"{len(ok_rows)} case(s) that actually ran.")
    lines.append(f"- Exact-line accuracy ({len(ok_rows)} cases ran): {correct}/{len(ok_rows)} "
                 f"({correct / len(ok_rows):.0%})" if ok_rows else "- no cases completed (all blocked by quota)")
    if error_cases:
        lines.append(f"- Accuracy on error cases ({len(error_cases)}): {error_correct}/{len(error_cases)} "
                     f"({error_correct / len(error_cases):.0%})")
    if no_error_cases:
        lines.append(f"- False-alarm rate on -1 cases ({len(no_error_cases)}): {false_alarms}/{len(no_error_cases)} "
                     f"({false_alarms / len(no_error_cases):.0%})")
    if agree_cases:
        lines.append(f"- SymPy-AI agreement rate (both gave a verdict, {len(agree_cases)} cases): "
                     f"{sympy_ai_agree}/{len(agree_cases)} ({sympy_ai_agree / len(agree_cases):.0%})")
    if ok_rows:
        lines.append(f"- Mean seconds per case: {mean_seconds:.1f}s")

    RESULTS_FILE.write_text("\n".join(lines) + "\n")
    print(f"\nWrote {RESULTS_FILE}")


if __name__ == "__main__":
    main()

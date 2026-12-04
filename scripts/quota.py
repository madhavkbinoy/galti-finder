"""Prints how much of today's Gemini free-tier quota has been used.

The free tier's daily quota resets at midnight Pacific time (mid-afternoon
IST), so "today" here means "since the last Pacific midnight", not the
calendar day in IST. Reads `.cache/usage.jsonl` (written by `app/llm/usage.py`
from every real API attempt); makes no network call of its own, and works
fine when that file is missing or empty.

Usage:
  python scripts/quota.py [--by-task] [--hours N]
"""

import argparse
import sys
from datetime import timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.llm import usage  # noqa: E402

ASSUMED_LIMIT = 20  # the free tier's typical per-model daily cap, used only until a real 429 tells us the actual one


def _fmt_ist(dt):
    return dt.astimezone(usage.IST).strftime("%H:%M IST")


def _print_table(by_model):
    header = f"{'model':<30}{'ok':>5}{'fail':>6}{'limit':>14}{'remaining':>11}  exhausted until"
    print(header)
    print("-" * len(header))
    for model in sorted(by_model):
        if model == "cache":
            continue
        stats = by_model[model]
        counts = stats["counts"]
        ok = counts.get("ok", 0)
        fail = sum(count for outcome, count in counts.items() if outcome not in ("ok", "cache"))
        limit = stats["limit"]
        limit_label = str(limit) if limit is not None else f"~{ASSUMED_LIMIT} (assumed)"
        remaining = (limit if limit is not None else ASSUMED_LIMIT) - ok - counts.get("bad_json", 0) - counts.get("error", 0)
        exhausted = stats["exhausted_until"]
        exhausted_label = _fmt_ist(exhausted) if exhausted else "-"
        print(f"{model:<30}{ok:>5}{fail:>6}{limit_label:>14}{remaining:>11}  {exhausted_label}")
        if fail:
            breakdown = ", ".join(f"{outcome}={count}" for outcome, count in sorted(counts.items()) if outcome != "ok")
            print(f"{'':<30}({breakdown})")


def _print_by_task(by_model):
    print("\nBy task:")
    for model in sorted(by_model):
        if model == "cache":
            continue
        for task, counts in sorted(by_model[model]["tasks"].items()):
            parts = ", ".join(f"{outcome}={count}" for outcome, count in sorted(counts.items()))
            print(f"  {model:<28} {task:<12} {parts}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--by-task", action="store_true", help="also break down calls per model per task")
    parser.add_argument("--hours", type=float, default=None,
                        help="look back this many hours instead of since the last Pacific midnight")
    args = parser.parse_args()

    now = usage.now_utc()
    if args.hours is not None:
        start = now - timedelta(hours=args.hours)
        window_label = f"last {args.hours:g}h (since {_fmt_ist(start)})"
    else:
        start = usage.quota_day_start(now)
        window_label = f"quota day since {start.strftime('%Y-%m-%d')} 00:00 PT ({_fmt_ist(start)})"

    entries = usage.entries_since(start)
    by_model = usage.summarise(entries)
    cache_hits = sum(1 for entry in entries if entry.get("outcome") == "cache")

    print(f"Usage ledger: {usage.LEDGER_PATH}")
    print(f"Window: {window_label}")
    print()

    real_models = {model: stats for model, stats in by_model.items() if model != "cache"}
    if not real_models:
        print("No real API attempts recorded in this window.")
    else:
        _print_table(real_models)

    print(f"\nCache hits (calls saved): {cache_hits}")

    if args.by_task and real_models:
        _print_by_task(real_models)


if __name__ == "__main__":
    main()

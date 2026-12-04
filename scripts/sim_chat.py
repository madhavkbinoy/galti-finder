"""Drive app.service directly (no HTTP server) through a full tutoring
session. Dev tool: enables the response cache by default so re-runs don't
burn the live quota (BUILD_PLAN 2b.1 / Phase 3 note).

Usage:
  python scripts/sim_chat.py --mode photo --question q.jpg w1.jpg \
      --script "oh wait it should be -1(x-3), so 2x(x-3) - 1(x-3) = 0|x = 1/2 or x = 3"
  python scripts/sim_chat.py --mode same_page w1.jpg --language Hinglish
"""

import argparse
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
os.environ.setdefault("LLM_CACHE", "1")

from app import service  # noqa: E402
from app.tutor.ladder import LEVELS  # noqa: E402
from app.tutor.leak_guard import normalise  # noqa: E402


def _messages(script):
    if script:
        return [m.strip() for m in script.split("|") if m.strip()]
    return iter(lambda: input("you> ").strip(), "")


def _check_for_leaks(tutor_messages, reference):
    if not reference:
        return []
    found = []
    for msg in tutor_messages:
        norm = normalise(msg)
        for form in reference.answer_forms:
            norm_form = normalise(form)
            if not norm_form or (len(norm_form) <= 2 and norm_form.isdigit()):
                continue
            if norm_form in norm:
                found.append(form)
    return found


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--mode", choices=["photo", "same_page", "typed"], required=True)
    parser.add_argument("--question", help="question photo (photo mode)")
    parser.add_argument("--typed", help="typed question (typed mode)")
    parser.add_argument("--language", choices=["English", "Hindi", "Hinglish"], default="English")
    parser.add_argument("--script", help="messages separated by |; interactive stdin if omitted")
    parser.add_argument("working", nargs="+", help="working photos, in page order")
    args = parser.parse_args()

    question_photo = Path(args.question).read_bytes() if args.question else None
    working_photos = [Path(p).read_bytes() for p in args.working]

    state = service.upload(args.mode, args.language, question_photo, args.typed, working_photos, None)
    state = service.confirm(state.id, None, {})

    opening = state.history[-1].text
    print(f"\n[opening] {opening}")
    tutor_messages = [opening]

    for message in _messages(args.script):
        print(f"you> {message}")
        state, tutor_item = service.turn(state.id, message)
        student_item = state.history[-2]
        level_name = LEVELS[state.ladder_level].name
        print(f"tutor [{state.phase}, {level_name}, {student_item.label}, verified={student_item.verified}]> "
             f"{tutor_item.text}")
        tutor_messages.append(tutor_item.text)
        if state.phase == "done":
            break

    leaks = _check_for_leaks(tutor_messages, state.reference)
    for form in leaks:
        print(f"LEAK: a tutor message contained '{form}'")
    print("no leaks" if not leaks else "LEAKS FOUND")

    print("\nCALLS:")
    for entry in state.calls:
        tag = "cache" if entry["cached"] else entry["model"]
        fallback_note = f" (fell back from: {', '.join(entry['fallbacks'])})" if entry["fallbacks"] else ""
        print(f"  [{entry['stage']:<8}] {entry['task']:<10} {tag:<22} {entry['seconds']:.1f}s{fallback_note}")


if __name__ == "__main__":
    main()

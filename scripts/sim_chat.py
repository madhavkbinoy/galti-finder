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
from app.image_prep import prepare_images, rotate_images  # noqa: E402
from app.tutor.ladder import LEVELS  # noqa: E402
from app.tutor.leak_guard import find_leak  # noqa: E402


def _parse_rotate(specs) -> dict:
    """--rotate w1=270 --rotate q=270 -> {"w1": 270, "q": 270}; simulates the
    student straightening a sideways photo with the browser's Rotate button."""
    rotations = {}
    for spec in specs or []:
        image_id, degrees = spec.split("=")
        rotations[image_id] = int(degrees)
    return rotations


def _rotate_photos(question_photo, working_photos, rotations):
    """service.upload takes raw bytes, not TaggedImages, so rotating before it
    sees them means round-tripping through prepare_images/rotate_images here."""
    if not rotations:
        return question_photo, working_photos
    images = rotate_images(prepare_images(question_photo, working_photos), rotations)
    rotated_question = next((img.jpeg for img in images if img.role == "question"), None)
    rotated_working = [img.jpeg for img in images if img.role == "working"]
    return rotated_question, rotated_working


def _messages(script):
    if script:
        return [m.strip() for m in script.split("|") if m.strip()]
    return iter(lambda: input("you> ").strip(), "")


def _student_text(state) -> str:
    """Everything the student has written themselves so far: their transcribed
    lines plus their chat messages (mirrors app.service._student_written_text,
    evaluated after the message is already in state.history)."""
    parts = [line.written for line in state.transcript.lines]
    parts += [item.text for item in state.history if item.role == "student"]
    return " ".join(parts)


def _leak_in(state, message_text) -> None:
    """Checks one tutor message with the real leak_guard.find_leak (not a
    simplified re-implementation), using the phase/student-text that actually
    applied when it was sent - find_leak skips phase "done" by design (the
    final celebration may state the answer) and skips any form the student
    already wrote themselves, and a check with its own looser copy of that
    logic would drift out of sync and misreport both exemptions as leaks."""
    if not state.reference:
        return None
    return find_leak(message_text, state.reference, state.diagnosis,
                     allow_corrected_step=True, phase=state.phase, student_text=_student_text(state))


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--mode", choices=["photo", "same_page", "typed"], required=True)
    parser.add_argument("--question", help="question photo (photo mode)")
    parser.add_argument("--typed", help="typed question (typed mode)")
    parser.add_argument("--language", choices=["English", "Hindi", "Hinglish"], default="English")
    parser.add_argument("--script", help="messages separated by |; interactive stdin if omitted")
    parser.add_argument("--rotate", action="append",
                        help="ID=DEG clockwise, repeatable, e.g. --rotate w1=270 (simulates the Rotate button)")
    parser.add_argument("working", nargs="+", help="working photos, in page order")
    args = parser.parse_args()

    question_photo = Path(args.question).read_bytes() if args.question else None
    working_photos = [Path(p).read_bytes() for p in args.working]
    question_photo, working_photos = _rotate_photos(question_photo, working_photos, _parse_rotate(args.rotate))

    state = service.upload(args.mode, args.language, question_photo, args.typed, working_photos, None)
    state = service.confirm(state.id, None, {})

    opening = state.history[-1].text
    print(f"\n[opening] {opening}")
    leaks = []
    leak = _leak_in(state, opening)
    if leak:
        leaks.append(leak)

    for message in _messages(args.script):
        print(f"you> {message}")
        state, tutor_item = service.turn(state.id, message)
        student_item = state.history[-2]
        level_name = LEVELS[state.ladder_level].name
        print(f"tutor [{state.phase}, {level_name}, {student_item.label}, verified={student_item.verified}]> "
             f"{tutor_item.text}")
        leak = _leak_in(state, tutor_item.text)
        if leak:
            leaks.append(leak)
        if state.phase == "done":
            break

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

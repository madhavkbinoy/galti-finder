"""Run the full "find the error" pipeline (transcribe + solve + diagnose +
locate) on photos and draw the chosen error line's box.

Usage:
  python scripts/try_analyse.py --mode photo --question q.jpg w1.jpg [w2.jpg ...]
  python scripts/try_analyse.py --mode same_page w1.jpg
  python scripts/try_analyse.py --mode typed --typed "Solve x^2 = 9" w1.jpg

Annotated images are written to out/ (git-ignored).
"""

import argparse
import io
import os
import sys
import time
from pathlib import Path

from PIL import Image, ImageDraw

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
os.environ.setdefault("LLM_CACHE", "1")  # reuse cached responses; never burns live quota by default

from app.image_prep import prepare_images, rotate_images  # noqa: E402
from app.llm.client import record_calls  # noqa: E402
from app.pipeline.analyse import analyse  # noqa: E402
from app.pipeline.transcriber import transcribe  # noqa: E402

OUT = Path(__file__).resolve().parent.parent / "out"
MARK = {True: "OK ", False: "BAD", None: " ? "}


def _parse_rotate(specs) -> dict:
    """--rotate w1=270 --rotate q=270 -> {"w1": 270, "q": 270}; simulates the
    student straightening a sideways photo with the browser's Rotate button."""
    rotations = {}
    for spec in specs or []:
        image_id, degrees = spec.split("=")
        rotations[image_id] = int(degrees)
    return rotations


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--mode", choices=["photo", "same_page", "typed"], required=True)
    parser.add_argument("--question", help="question photo (photo mode)")
    parser.add_argument("--typed", help="typed question (typed mode)")
    parser.add_argument("--rotate", action="append",
                        help="ID=DEG clockwise, repeatable, e.g. --rotate w1=270 (simulates the Rotate button)")
    parser.add_argument("working", nargs="+", help="working photos, in page order")
    args = parser.parse_args()

    question = Path(args.question).read_bytes() if args.question else None
    images = prepare_images(question, [Path(p).read_bytes() for p in args.working])
    rotations = _parse_rotate(args.rotate)
    images = rotate_images(images, rotations)

    t0 = time.time()
    with record_calls() as log:
        transcript = transcribe(images, args.mode, args.typed)
        t1 = time.time()
        analysis = analyse(transcript, images)
    t2 = time.time()

    print(f"\nTranscribed in {t1 - t0:.1f}s, analysed in {t2 - t1:.1f}s")
    print(f"Rotations applied before transcription (simulating the Rotate button): {rotations if rotations else '(none)'}")
    print("CALLS:")
    for entry in log:
        tag = "cache" if entry["cached"] else entry["model"]
        fallback_note = f" (fell back from: {', '.join(entry['fallbacks'])})" if entry["fallbacks"] else ""
        print(f"  {entry['task']:<12} {tag:<22} {entry['seconds']:.1f}s{fallback_note}")
    print(f"QUESTION: {analysis.transcript.question_text}")
    if analysis.transcript.diagram_description:
        print(f"  figure: {analysis.transcript.diagram_description}")

    for line in analysis.transcript.lines:
        print(f"  [{MARK[line.sympy_ok]}] {line.index}. ({line.image_id}, {line.kind}) {line.written}")
        print(f"         sympy: {line.sympy}")

    print("\nREFERENCE:")
    for i, step in enumerate(analysis.reference.steps, start=1):
        print(f"  {i}. {step}")
    print(f"  final answer: {analysis.reference.final_answer}")
    print(f"  final sympy: {analysis.reference.final_sympy}  kind: {analysis.reference.final_kind}")
    print(f"  answer forms: {analysis.reference.answer_forms}")

    d = analysis.diagnosis
    print("\nDIAGNOSIS:")
    print(f"  first_error_line: {d.first_error_line}")
    print(f"  error_description: {d.error_description}")
    print(f"  correct_so_far: {d.correct_so_far}")
    print(f"  understanding_type: {d.understanding_type}  confidence: {d.confidence}")
    print(f"  corrected_step: {d.corrected_step}")
    print(f"  takeaway: {d.takeaway}")

    loc = analysis.location
    print("\nLOCATION:")
    print(f"  line: {loc.line}  image_id: {loc.image_id}  box_2d: {loc.box_2d}")
    print(f"  source: {loc.source}  confident: {loc.confident}  mode: {loc.mode}")

    OUT.mkdir(exist_ok=True)
    by_id = {img.id: img for img in images}
    for img_id, img in by_id.items():
        if img.role != "working":
            continue
        pil = Image.open(io.BytesIO(img.jpeg))
        draw = ImageDraw.Draw(pil)
        for line in analysis.transcript.lines:
            if line.image_id != img_id or not line.box_2d:
                continue
            ymin, xmin, ymax, xmax = line.box_2d
            box = [xmin * img.width / 1000, ymin * img.height / 1000, xmax * img.width / 1000, ymax * img.height / 1000]
            is_error_line = loc.line == line.index and loc.image_id == img_id
            colour = "red" if is_error_line else "lightgrey"
            width = 6 if is_error_line else 2
            draw.rectangle(box, outline=colour, width=width)
            draw.text((box[0] - 30, box[1]), str(line.index), fill=colour)
        path = OUT / f"{Path(args.working[0]).stem}_{img_id}_analysis.jpg"
        pil.save(path)
        print(f"Boxes drawn: {path}")


if __name__ == "__main__":
    main()

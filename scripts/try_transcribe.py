"""Run the transcriber + SymPy checker on photos and draw the boxes.

Usage:
  python scripts/try_transcribe.py --mode photo --question q.jpg w1.jpg [w2.jpg ...]
  python scripts/try_transcribe.py --mode same_page w1.jpg
  python scripts/try_transcribe.py --mode typed --typed "Solve x^2 = 9" w1.jpg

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
from app.pipeline.transcriber import transcribe  # noqa: E402
from app.verify.sympy_checker import check_lines  # noqa: E402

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
    images = rotate_images(images, _parse_rotate(args.rotate))

    start = time.time()
    transcript = transcribe(images, args.mode, args.typed)
    elapsed = time.time() - start

    statuses = check_lines((transcript.question_sympy, transcript.question_kind),
                           [(line.sympy, line.kind) for line in transcript.lines])

    print(f"\nTranscribed in {elapsed:.1f}s")
    print(f"QUESTION: {transcript.question_text}")
    print(f"  sympy={transcript.question_sympy}  kind={transcript.question_kind}  diagram={transcript.has_diagram}")
    if transcript.diagram_description:
        print(f"  figure: {transcript.diagram_description}")
    for line, status in zip(transcript.lines, statuses):
        print(f"  [{MARK[status]}] {line.index}. ({line.image_id}, {line.kind}) {line.written}")
        print(f"         sympy: {line.sympy}")

    OUT.mkdir(exist_ok=True)
    by_id = {img.id: img for img in images}
    for img_id, img in by_id.items():
        if img.role != "working":
            continue
        pil = Image.open(io.BytesIO(img.jpeg))
        draw = ImageDraw.Draw(pil)
        for line, status in zip(transcript.lines, statuses):
            if line.image_id != img_id or not line.box_2d:
                continue
            ymin, xmin, ymax, xmax = line.box_2d
            box = [xmin * img.width / 1000, ymin * img.height / 1000, xmax * img.width / 1000, ymax * img.height / 1000]
            colour = {True: "green", False: "red", None: "orange"}[status]
            draw.rectangle(box, outline=colour, width=4)
            draw.text((box[0] - 30, box[1]), str(line.index), fill=colour)
        path = OUT / f"{Path(args.working[0]).stem}_{img_id}_boxes.jpg"
        pil.save(path)
        print(f"Boxes drawn: {path}")


if __name__ == "__main__":
    main()

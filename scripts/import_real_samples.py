"""Copy the user's real photos into samples/real/, downscaled for the repo.

Only EXIF orientation is applied (as the phone recorded it), never a manual
fix: the sideways photos must stay sideways here so they exercise the
orientation pipeline (BUILD_PLAN 2b.2/2b.4). Re-runnable.

Usage: python scripts/import_real_samples.py
"""

import sys
from pathlib import Path

from PIL import Image, ImageOps

ROOT = Path(__file__).resolve().parent.parent
SOURCE = ROOT / "question and answer"
OUT = ROOT / "samples" / "real"
MAX_SIDE = 1600
QUALITY = 85

FILES = {
    "q1_linear_same_page.jpg": "qna not separate/IMG_5044.JPG",
    "q2_quadratic_question.jpg": "qna separate/q1/IMG_5045.JPG",
    "q2_quadratic_w1.jpg": "qna separate/q1 answer/IMG_5046.JPG",
    "q3_ap_question.jpg": "qna separate/q2/IMG_5047.JPG",
    "q3_ap_w1.jpg": "qna separate/q2 answer/IMG_5048.JPG",
    "q4_trig_same_page.jpg": "qna not separate/IMG_5049.JPG",
}


def main():
    if not SOURCE.exists():
        sys.exit(f"{SOURCE} not found; this script only runs with the user's own photos in place.")
    OUT.mkdir(parents=True, exist_ok=True)
    for name, src in FILES.items():
        img = Image.open(SOURCE / src)
        img = ImageOps.exif_transpose(img).convert("RGB")  # EXIF only; sideways stays sideways
        img.thumbnail((MAX_SIDE, MAX_SIDE))
        img.save(OUT / name, "JPEG", quality=QUALITY)
        print(f"wrote {OUT / name} ({img.width}x{img.height})")


if __name__ == "__main__":
    main()

"""Render handwriting-style test pages (macOS fonts) so the pipeline can be
tested before real photos exist. Real photos in samples/ are the actual test.

Usage: python scripts/make_synthetic_samples.py
"""

import random
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter, ImageFont

OUT = Path(__file__).resolve().parent.parent / "samples" / "synthetic"
HAND = "/System/Library/Fonts/Supplemental/Bradley Hand Bold.ttf"
PRINT = "/System/Library/Fonts/Supplemental/Times New Roman.ttf"

SAMPLES = {
    # separate question photo; sign slip when taking out a common factor
    "quadratic": {
        "question": ["Exercise 4.2  Q1(iii)", "Solve by factorisation:", "2x² − 7x + 3 = 0"],
        "working": [["2x² − 6x − x + 3 = 0", "2x(x − 3) + 1(x − 3) = 0",
                     "(2x + 1)(x − 3) = 0", "x = −1/2 ,  x = 3"]],
    },
    # question copied at the top of the page; (a+b)^2 = a^2 + b^2
    "identity_same_page": {
        "question": None,
        "working": [["Q. Prove (sinA + cosA)² = 1 + 2 sinA cosA", "",
                     "LHS = (sinA + cosA)²", "= sin²A + cos²A", "= 1", "= RHS"]],
    },
    # two pages of working; arithmetic slip while adding the equations
    "linear_two_pages": {
        "question": ["Solve:", "2x + y = 5", "x − y = 1"],
        "working": [["Adding the two equations,", "3x = 4"],
                    ["x = 4/3", "y = 5 − 2(4/3) = 7/3"]],
    },
    # separate question photo; arithmetic slip in the last multiplication
    "area_arithmetic": {
        "question": ["Find the area of a circle of radius 7 cm", "(use π = 22/7)."],
        "working": [["Area = πr²", "= 22/7 × 7 × 7", "= 22 × 14", "= 308 cm²"]],
    },
    # question copied at the top of the page; fully correct
    "ap_correct": {
        "question": None,
        "working": [["Q. Find the 10th term of the AP 2, 7, 12, ...", "",
                     "a = 2, d = 5", "a(10) = a + 9d", "= 2 + 9 × 5", "= 47"]],
    },
    # separate question photo, figure described in text only; ratio inverted
    "heights_ratio": {
        "question": ["A tower stands vertically on the ground. From a point", "30 m from the foot of the tower,",
                     "the angle of elevation of the top is 30°.", "Find the height of the tower."],
        "working": [["tan 30° = 30/h", "1/√3 = 30/h", "h = 30√3 m"]],
    },
}


def render(lines, font_path, size, slant):
    img = Image.new("RGB", (1200, 160 + 110 * len(lines)), (250, 248, 240))
    draw = ImageDraw.Draw(img)
    for y in range(60, img.height, 55):  # ruled notebook lines
        draw.line([(0, y), (img.width, y)], fill=(200, 215, 235), width=2)
    font = ImageFont.truetype(font_path, size)
    for i, text in enumerate(lines):
        x = 70 + random.randint(-10, 10)
        draw.text((x, 70 + i * 110 + random.randint(-6, 6)), text, font=font, fill=(25, 35, 90))
    img = img.rotate(slant, expand=True, fillcolor=(250, 248, 240))
    return img.filter(ImageFilter.GaussianBlur(0.6))


def main():
    random.seed(7)
    OUT.mkdir(parents=True, exist_ok=True)
    for name, sample in SAMPLES.items():
        if sample["question"]:
            render(sample["question"], PRINT, 48, 0).save(OUT / f"{name}_question.jpg", quality=90)
        for page, lines in enumerate(sample["working"], start=1):
            render(lines, HAND, 58, random.uniform(-2.5, 2.5)).save(OUT / f"{name}_w{page}.jpg", quality=90)
    print(f"Wrote samples to {OUT}")


if __name__ == "__main__":
    main()

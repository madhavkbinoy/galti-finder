"""Phase 2b.2: sideways photos (phone upright, notebook page turned) carry no
EXIF rotation, so Gemini reports the fix and these pure functions apply it.
"""

import io

from PIL import Image

from app.image_prep import orient, rotate_box, rotate_image
from app.models import Line, TaggedImage, Transcript


def _jpeg(img: Image.Image) -> bytes:
    buf = io.BytesIO()
    img.save(buf, "JPEG", quality=90)
    return buf.getvalue()


def test_rotate_box_each_angle():
    box = [100, 200, 400, 600]
    assert rotate_box(box, 0) == box
    assert rotate_box(box, 90) == [200, 600, 600, 900]
    assert rotate_box(box, 180) == [600, 400, 900, 800]
    assert rotate_box(box, 270) == [400, 100, 800, 400]


def test_four_quarter_turns_return_the_original_box():
    box = [137, 42, 561, 733]
    rotated = box
    for _ in range(4):
        rotated = rotate_box(rotated, 90)
    assert rotated == box


def test_rotate_box_moves_the_centre_the_right_way():
    # A box pinned to the top-left corner should land top-right after a
    # 90 degree clockwise turn, the way a physical photo would.
    top_left = [0, 0, 100, 100]
    assert rotate_box(top_left, 90) == [0, 900, 100, 1000]


def test_rotate_image_swaps_dimensions_for_90_and_270():
    img = Image.new("RGB", (200, 100), "white")
    tagged = TaggedImage(id="w1", role="working", page=1, width=200, height=100, jpeg=_jpeg(img))

    rotated_90 = rotate_image(tagged, 90)
    assert (rotated_90.width, rotated_90.height) == (100, 200)

    rotated_270 = rotate_image(tagged, 270)
    assert (rotated_270.width, rotated_270.height) == (100, 200)

    rotated_180 = rotate_image(tagged, 180)
    assert (rotated_180.width, rotated_180.height) == (200, 100)

    assert rotate_image(tagged, 0) is tagged


def _mean_brightness(img: Image.Image, box_px) -> float:
    x0, y0, x1, y1 = [int(round(v)) for v in box_px]
    region = img.crop((x0, y0, x1, y1)).convert("L")
    pixels = list(region.getdata())
    return sum(pixels) / len(pixels)


def test_orient_fixes_a_sideways_photo_and_its_box():
    # Build an upright 200x100 photo with a black rectangle at a known box.
    upright = Image.new("RGB", (200, 100), "white")
    rect_px = (20, 10, 60, 40)  # x0, y0, x1, y1
    for x in range(rect_px[0], rect_px[2]):
        for y in range(rect_px[1], rect_px[3]):
            upright.putpixel((x, y), (0, 0, 0))
    upright_box = [100, 100, 400, 300]  # [ymin, xmin, ymax, xmax] normalised to 0-1000

    # Simulate a sideways capture: the page was turned 90 degrees counter-
    # clockwise relative to the phone, so the raw photo is rotated that way.
    sideways = upright.transpose(Image.ROTATE_90)
    sideways_box = rotate_box(upright_box, 270)  # as Gemini would report it, pre-rotation

    images = [TaggedImage(id="w1", role="working", page=1, width=sideways.width, height=sideways.height,
                          jpeg=_jpeg(sideways))]
    transcript = Transcript(
        question_text="Q", question_source="photo",
        rotations={"w1": 90},
        lines=[Line(index=1, written="x", image_id="w1", box_2d=sideways_box)],
    )

    oriented_images, updated = orient(images, transcript)

    assert updated.rotations == {}
    oriented = oriented_images[0]
    assert (oriented.width, oriented.height) == (upright.width, upright.height)

    box = updated.lines[0].box_2d
    assert box == upright_box

    pil = Image.open(io.BytesIO(oriented.jpeg))
    box_px = (box[1] * pil.width / 1000, box[0] * pil.height / 1000,
              box[3] * pil.width / 1000, box[2] * pil.height / 1000)
    inside = _mean_brightness(pil, box_px)
    assert inside < 255 * 0.03  # the box is almost entirely the black rectangle

    outside_strip = _mean_brightness(pil, (0, 0, pil.width, 5))  # a strip clearly outside the box
    assert outside_strip > 255 * 0.97

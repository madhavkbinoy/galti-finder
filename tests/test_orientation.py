"""Sideways photos (phone upright, notebook page turned) are fixed by the
student with a manual Rotate button before upload (no automatic detection),
so `rotate_image` is the only orientation helper left to test here.
"""

import io

from PIL import Image

from app.image_prep import rotate_image
from app.models import TaggedImage


def _jpeg(img: Image.Image) -> bytes:
    buf = io.BytesIO()
    img.save(buf, "JPEG", quality=90)
    return buf.getvalue()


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


def test_rotate_image_four_quarter_turns_return_to_the_original_size():
    img = Image.new("RGB", (240, 120), "white")
    tagged = TaggedImage(id="w1", role="working", page=1, width=240, height=120, jpeg=_jpeg(img))

    rotated = tagged
    for _ in range(4):
        rotated = rotate_image(rotated, 90)
    assert (rotated.width, rotated.height) == (tagged.width, tagged.height)

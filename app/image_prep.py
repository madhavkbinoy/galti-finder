"""Normalise uploaded photos so Gemini and the browser see the same pixels.

Phones store rotation as EXIF metadata instead of rotating the pixels. If we
sent the raw file, Gemini could see it sideways while the browser shows it
upright, and every bounding box would land in the wrong place.
"""

import io
from typing import Dict, List, Optional, Tuple

from PIL import Image, ImageOps, UnidentifiedImageError
from pillow_heif import register_heif_opener

from .config import settings
from .models import TaggedImage, Transcript

register_heif_opener()  # iPhone photos are often HEIC


class ImageError(ValueError):
    pass


def normalise(raw: bytes):
    try:
        img = Image.open(io.BytesIO(raw))
        img = ImageOps.exif_transpose(img).convert("RGB")
    except (UnidentifiedImageError, OSError) as exc:
        raise ImageError("That file isn't an image we can read.") from exc
    img.thumbnail((settings.image_max_side, settings.image_max_side))
    buf = io.BytesIO()
    img.save(buf, "JPEG", quality=88)
    return buf.getvalue(), img.width, img.height


def prepare_images(question_photo: Optional[bytes], working_photos: List[bytes]) -> List[TaggedImage]:
    if not working_photos:
        raise ImageError("Please add at least one photo of your working.")
    if len(working_photos) > settings.max_working_pages:
        raise ImageError(f"Please upload at most {settings.max_working_pages} pages of working.")

    images = []
    if question_photo:
        jpeg, w, h = normalise(question_photo)
        images.append(TaggedImage(id="q", role="question", width=w, height=h, jpeg=jpeg))
    for page, raw in enumerate(working_photos, start=1):
        jpeg, w, h = normalise(raw)
        images.append(TaggedImage(id=f"w{page}", role="working", page=page, width=w, height=h, jpeg=jpeg))
    return images


# --- orientation --------------------------------------------------------------
# Some photos are sideways: the phone was held upright but the notebook page was
# turned, so EXIF carries no rotation and the pixels themselves need fixing.
# Gemini reports this per image (see transcribe.txt); these functions make the
# images upright and rewrite the boxes Gemini gave (relative to the as-sent
# image) to match, so the browser and the pipeline always agree on pixels.

ROTATE_TRANSPOSE = {90: Image.ROTATE_270, 180: Image.ROTATE_180, 270: Image.ROTATE_90}


def rotate_box(box: List[int], degrees_cw: int) -> List[int]:
    ymin, xmin, ymax, xmax = box
    if degrees_cw == 90:
        return [xmin, 1000 - ymax, xmax, 1000 - ymin]
    if degrees_cw == 180:
        return [1000 - ymax, 1000 - xmax, 1000 - ymin, 1000 - xmin]
    if degrees_cw == 270:
        return [1000 - xmax, ymin, 1000 - xmin, ymax]
    return list(box)


def rotate_image(image: TaggedImage, degrees_cw: int) -> TaggedImage:
    if degrees_cw == 0:
        return image
    pil = Image.open(io.BytesIO(image.jpeg)).transpose(ROTATE_TRANSPOSE[degrees_cw])
    buf = io.BytesIO()
    pil.save(buf, "JPEG", quality=88)
    width, height = (image.height, image.width) if degrees_cw in (90, 270) else (image.width, image.height)
    return image.model_copy(update={"jpeg": buf.getvalue(), "width": width, "height": height})


def orient(images: List[TaggedImage], transcript: Transcript,
          overrides: Optional[Dict[str, int]] = None) -> Tuple[List[TaggedImage], Transcript]:
    rotations = overrides if overrides is not None else transcript.rotations
    oriented = [rotate_image(img, rotations.get(img.id, 0)) for img in images]

    updated = transcript.model_copy(deep=True)
    for line in updated.lines:
        degrees = rotations.get(line.image_id, 0)
        if degrees and line.box_2d:
            line.box_2d = rotate_box(line.box_2d, degrees)
    updated.rotations = {}
    return oriented, updated

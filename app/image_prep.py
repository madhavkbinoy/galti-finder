"""Normalise uploaded photos so Gemini and the browser see the same pixels.

Phones store rotation as EXIF metadata instead of rotating the pixels. If we
sent the raw file, Gemini could see it sideways while the browser shows it
upright, and every bounding box would land in the wrong place.
"""

import io
from typing import List, Optional

from PIL import Image, ImageOps, UnidentifiedImageError
from pillow_heif import register_heif_opener

from .config import settings
from .models import TaggedImage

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

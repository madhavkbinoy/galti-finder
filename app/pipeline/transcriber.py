"""Call 1: read the question and the student's working from the photos.

All images go to Gemini in one call. The question is read normally; the
working is copied exactly, mistakes included, so the checker can find them.
"""

from typing import List, Optional

from ..llm.client import generate_json
from ..models import Line, QuestionMode, TaggedImage, Transcript

VALID_KINDS = {"equation", "system", "expression", "arithmetic", "reasoning"}

QUESTION_RULES = {
    "photo": (
        "Image q contains the question, printed or handwritten. Read it accurately; this is the official "
        "question, so read it normally. If it has a figure, set has_diagram to true and describe the figure "
        "(labels, given lengths and angles) in diagram_description."
    ),
    "same_page": (
        "There is no separate question image. The question is written at the top of Image w1, before the "
        "working. Read it into question_text and do not include it in lines. If the question has a figure, "
        "set has_diagram and describe it."
    ),
    "typed": (
        "The student typed the question; use it exactly as question_text:\n<<<\n$typed\n>>>\n"
        "Set has_diagram to false unless the text refers to a figure."
    ),
}


class TranscriptionError(ValueError):
    pass


def _clean_box(box) -> Optional[List[int]]:
    if not isinstance(box, list) or len(box) != 4:
        return None
    try:
        ymin, xmin, ymax, xmax = (max(0, min(1000, int(v))) for v in box)
    except (TypeError, ValueError):
        return None
    if ymin >= ymax or xmin >= xmax:
        return None
    return [ymin, xmin, ymax, xmax]


def _kind(value) -> str:
    return value if value in VALID_KINDS else "reasoning"


VALID_ROTATIONS = {0, 90, 180, 270}


def _clean_rotations(raw, image_ids) -> dict:
    rotations = {}
    for image_id, degrees in (raw or {}).items():
        if image_id not in image_ids:
            continue
        rotations[image_id] = degrees if degrees in VALID_ROTATIONS else 0
    return rotations


def transcribe(images: List[TaggedImage], mode: QuestionMode, typed_question: Optional[str] = None) -> Transcript:
    if mode == "photo" and not any(img.role == "question" for img in images):
        raise TranscriptionError("Please add a photo of the question.")
    if mode == "typed" and not (typed_question or "").strip():
        raise TranscriptionError("Please type the question.")

    rules = QUESTION_RULES[mode]
    if mode == "typed":
        rules = rules.replace("$typed", typed_question.strip())
    data = generate_json("transcribe", {"question_rules": rules}, images=images)

    if not data.get("readable", True):
        raise TranscriptionError("I couldn't read your working. Try a clearer, well-lit photo.")

    working_ids = [img.id for img in images if img.role == "working"]
    lines = []
    for raw in data.get("lines") or []:
        written = str(raw.get("written") or "").strip()
        if not written or raw.get("is_question_restatement"):
            continue
        kind = _kind(raw.get("kind"))
        image_id = raw.get("image_id") if raw.get("image_id") in working_ids else working_ids[0]
        lines.append(Line(
            index=len(lines) + 1,
            written=written,
            sympy=raw.get("sympy") if kind != "reasoning" else None,
            kind=kind,
            image_id=image_id,
            box_2d=_clean_box(raw.get("box_2d")),
        ))
    if not lines:
        raise TranscriptionError("I couldn't find any working in the photo. Is the right page uploaded?")

    question_text = typed_question.strip() if mode == "typed" else str(data.get("question_text") or "").strip()
    all_ids = [img.id for img in images]
    return Transcript(
        question_text=question_text,
        question_sympy=data.get("question_sympy"),
        question_kind=_kind(data.get("question_kind")),
        question_source=mode,
        has_diagram=bool(data.get("has_diagram")),
        diagram_description=data.get("diagram_description"),
        rotations=_clean_rotations(data.get("rotations"), all_ids),
        lines=lines,
    )

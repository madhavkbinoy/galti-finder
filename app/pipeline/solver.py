"""Call 2: solve the question from scratch, blind to the student's working.

A reference solution lets the diagnoser compare the student's steps against a
correct method without ever having seen them - so it can't be biased by
whatever the student wrote.
"""

from typing import List

from ..llm.client import generate_json
from ..models import Reference, TaggedImage, Transcript

VALID_KINDS = {"equation", "system", "expression", "arithmetic", "reasoning"}


def _kind(value) -> str:
    return value if value in VALID_KINDS else "reasoning"


def diagram_note(transcript: Transcript) -> str:
    """The $diagram_note text shared by the solve and diagnose prompts."""
    if not transcript.has_diagram:
        return "There is no figure."
    return f"A figure is attached as an image: {transcript.diagram_description or '(see image)'}"


def diagram_image(transcript: Transcript, images: List[TaggedImage]):
    """The question figure to attach, per the rule in BUILD_PLAN 2.2: image q in
    photo mode, w1 in same_page mode (the question is copied there), none in typed mode."""
    if not transcript.has_diagram or transcript.question_source == "typed":
        return None
    image_id = "q" if transcript.question_source == "photo" else "w1"
    return next((img for img in images if img.id == image_id), None)


def solve(transcript: Transcript, images: List[TaggedImage]) -> Reference:
    variables = {"question": transcript.question_text, "diagram_note": diagram_note(transcript)}
    image = diagram_image(transcript, images)
    call_images = [image] if image else None

    data = generate_json("solve", variables, images=call_images)

    steps = [str(s) for s in (data.get("steps") or [])]
    answer_forms = [str(s) for s in (data.get("answer_forms") or [])]
    return Reference(
        steps=steps,
        final_answer=str(data.get("final_answer") or ""),
        final_sympy=data.get("final_sympy"),
        final_kind=_kind(data.get("final_kind")),
        answer_forms=answer_forms,
    )

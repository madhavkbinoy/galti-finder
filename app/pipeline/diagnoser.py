"""Call 3: find the earliest wrong line, comparing the student's working
against the blind reference solution, method-independently.
"""

from typing import List, Set, Tuple

from ..llm.client import generate_json
from ..models import Diagnosis, Reference, TaggedImage, Transcript
from .solver import diagram_image, diagram_note

VALID_KINDS = {"equation", "system", "expression", "arithmetic", "reasoning"}
VALID_UNDERSTANDING = {"careless", "misinterpret", "right_idea", "imprecise", "guess", "none"}
VALID_CONFIDENCE = {"high", "medium", "low"}


def _kind(value) -> str:
    return value if value in VALID_KINDS else "reasoning"


def _format_reference(reference: Reference) -> str:
    steps = "\n".join(f"{i}. {step}" for i, step in enumerate(reference.steps, start=1))
    return f"{steps}\nFinal answer: {reference.final_answer}"


def _format_lines(transcript: Transcript) -> str:
    return "\n".join(f"{line.index}. {line.written}" for line in transcript.lines)


def _coerce_first_error_line(value, num_lines: int) -> int:
    try:
        value = int(value)
    except (TypeError, ValueError):
        return -1
    return value if 1 <= value <= num_lines else -1


def diagnose(transcript: Transcript, reference: Reference, images: List[TaggedImage],
             edited_indices: Set[int] = set(), question_edited: bool = False) -> Tuple[Diagnosis, Transcript]:
    resympy_indices = sorted(edited_indices)
    variables = {
        "question": transcript.question_text,
        "diagram_note": diagram_note(transcript),
        "reference": _format_reference(reference),
        "lines": _format_lines(transcript),
        "resympy_indices": ", ".join(str(i) for i in resympy_indices) if resympy_indices else "none",
        "question_resympy": "yes" if question_edited else "no",
    }
    image = diagram_image(transcript, images)
    call_images = [image] if image else None

    data = generate_json("diagnose", variables, images=call_images)

    understanding = data.get("understanding_type")
    confidence = data.get("confidence")
    diagnosis = Diagnosis(
        first_error_line=_coerce_first_error_line(data.get("first_error_line"), len(transcript.lines)),
        error_description=str(data.get("error_description") or ""),
        correct_so_far=str(data.get("correct_so_far") or ""),
        understanding_type=understanding if understanding in VALID_UNDERSTANDING else "none",
        confidence=confidence if confidence in VALID_CONFIDENCE else "medium",
        corrected_step=data.get("corrected_step"),
        corrected_step_sympy=data.get("corrected_step_sympy"),
        takeaway=str(data.get("takeaway") or ""),
    )

    updated = transcript.model_copy(deep=True)
    by_index = {line.index: line for line in updated.lines}
    for entry in data.get("resympy") or []:
        line = by_index.get(entry.get("index"))
        if line is None:
            continue
        line.sympy = entry.get("sympy")
        line.kind = _kind(entry.get("kind"))
    if question_edited:
        updated.question_sympy = data.get("question_sympy")
        updated.question_kind = _kind(data.get("question_kind"))

    return diagnosis, updated

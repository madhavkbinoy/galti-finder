"""Runs the whole "find the error" pipeline for one attempt: blind reference
solution, AI diagnosis, SymPy checks, then the pure locator rules.
"""

from typing import List, Optional, Set, Tuple

from ..models import Analysis, Reference, TaggedImage, Transcript
from ..verify.sympy_checker import check_lines
from .diagnoser import diagnose
from .locator import locate
from .solver import solve


def run_checks(transcript: Transcript) -> Tuple[List[Optional[bool]], Transcript]:
    statuses = check_lines((transcript.question_sympy, transcript.question_kind),
                           [(line.sympy, line.kind) for line in transcript.lines])
    updated = transcript.model_copy(deep=True)
    for line, status in zip(updated.lines, statuses):
        line.sympy_ok = status
    return statuses, updated


def analyse(transcript: Transcript, images: List[TaggedImage], reference: Optional[Reference] = None,
            edited_indices: Set[int] = set(), question_edited: bool = False) -> Analysis:
    if reference is None or question_edited:
        reference = solve(transcript, images)

    diagnosis, updated_transcript = diagnose(transcript, reference, images, edited_indices, question_edited)
    statuses, checked_transcript = run_checks(updated_transcript)
    location = locate(checked_transcript, statuses, diagnosis)

    return Analysis(transcript=checked_transcript, reference=reference, diagnosis=diagnosis, location=location)

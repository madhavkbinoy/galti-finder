"""Combines the SymPy verdicts and the AI diagnosis into one error location.

Pure code, no AI: see BUILD_PLAN 2.4 for the rule table this implements.
"""

from typing import List, Optional

from ..models import Diagnosis, ErrorLocation, Transcript


def _sympy_idx(statuses: List[Optional[bool]]) -> Optional[int]:
    for i, status in enumerate(statuses, start=1):
        if status is False:
            return i
    return None


def _line_fields(transcript: Transcript, line_no: int):
    line = transcript.lines[line_no - 1]
    return line.image_id, line.box_2d


def locate(transcript: Transcript, statuses: List[Optional[bool]], diagnosis: Diagnosis) -> ErrorLocation:
    sympy_idx = _sympy_idx(statuses)
    ai_idx = diagnosis.first_error_line if diagnosis.first_error_line >= 1 else None

    def status(i):
        return statuses[i - 1]

    if sympy_idx is None and ai_idx is None:
        return ErrorLocation(line=None, source="none", confident=diagnosis.confidence != "low", mode="no_error")

    if sympy_idx is not None and sympy_idx == ai_idx:
        image_id, box_2d = _line_fields(transcript, sympy_idx)
        return ErrorLocation(line=sympy_idx, image_id=image_id, box_2d=box_2d,
                              source="agree", confident=True, mode="tutor")

    if sympy_idx is not None and ai_idx is not None and ai_idx < sympy_idx and status(ai_idx) is not True:
        image_id, box_2d = _line_fields(transcript, ai_idx)
        confident = diagnosis.confidence == "high"
        return ErrorLocation(line=ai_idx, image_id=image_id, box_2d=box_2d, source="ai", confident=confident,
                              mode="tutor" if confident else "ask_to_explain")

    if sympy_idx is not None and ai_idx is not None:
        image_id, box_2d = _line_fields(transcript, sympy_idx)
        return ErrorLocation(line=sympy_idx, image_id=image_id, box_2d=box_2d,
                              source="sympy", confident=True, mode="tutor")

    if sympy_idx is not None and ai_idx is None:
        image_id, box_2d = _line_fields(transcript, sympy_idx)
        return ErrorLocation(line=sympy_idx, image_id=image_id, box_2d=box_2d,
                              source="sympy", confident=False, mode="ask_to_explain")

    # sympy_idx is None, ai_idx is set
    if status(ai_idx) is True:
        image_id, box_2d = _line_fields(transcript, ai_idx)
        return ErrorLocation(line=ai_idx, image_id=image_id, box_2d=box_2d,
                              source="ai", confident=False, mode="ask_to_explain")

    image_id, box_2d = _line_fields(transcript, ai_idx)
    confident = diagnosis.confidence == "high"
    return ErrorLocation(line=ai_idx, image_id=image_id, box_2d=box_2d, source="ai", confident=confident,
                          mode="tutor" if confident else "ask_to_explain")

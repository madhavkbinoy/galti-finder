"""SymPy-backed verification of what the student writes mid-conversation.

Pure code: the assessor's AI label can be wrong about correctness, so these
functions give state_machine a deterministic override wherever SymPy can
parse the student's maths (see BUILD_PLAN 3.5).
"""

from typing import Optional, Tuple

import sympy as sp

from ..models import Assessment, SessionState
from ..verify.sympy_checker import check_arithmetic, follows, is_solved_form, parse


def _reference_before_error(state: SessionState) -> Tuple[Optional[str], str]:
    """The last checkable line before the error line, or the question itself."""
    error_line = state.location.line if state.location else None
    before = state.transcript.lines[: (error_line or 1) - 1]
    for line in reversed(before):
        if line.sympy and line.kind not in ("arithmetic", "reasoning"):
            return line.sympy, line.kind
    return state.transcript.question_sympy, state.transcript.question_kind


def verify_fix(state: SessionState, assessment: Assessment) -> Optional[bool]:
    if not state.location or not state.location.line:
        return None
    error_line = state.transcript.lines[state.location.line - 1]
    student = parse(assessment.student_math_sympy)
    if student is None:
        return None

    if error_line.kind == "arithmetic":
        return check_arithmetic(student)

    ref_sympy, ref_kind = _reference_before_error(state)
    reference = parse(ref_sympy)
    if reference is None:
        return None

    if sp.srepr(reference) == sp.srepr(student):
        return None  # they just copied the line before, not a fix

    return follows(reference, ref_kind, student, assessment.student_math_kind)


def verify_final(state: SessionState, assessment: Assessment) -> Optional[bool]:
    if not state.reference or not state.reference.final_sympy:
        return None
    final = parse(state.reference.final_sympy)
    student = parse(assessment.student_math_sympy)
    if final is None or student is None:
        return None

    final_kind = state.reference.final_kind
    if final_kind == "arithmetic":
        return check_arithmetic([final, student])
    if not is_solved_form(student, assessment.student_math_kind):
        return None
    return follows(final, final_kind, student, assessment.student_math_kind)

"""SymPy-backed verification of what the student writes mid-conversation.

Pure code: the assessor's AI label can be wrong about correctness, so these
functions give state_machine a deterministic override wherever SymPy can
parse the student's maths (see BUILD_PLAN 3.5).
"""

import re
from typing import Optional, Tuple

import sympy as sp

from ..models import Assessment, SessionState
from ..verify.sympy_checker import check_arithmetic, follows, is_solved_form, parse, parse_chain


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
    statements = _statements(assessment.student_math_sympy)
    student = statements[0] if statements else None  # the fix; later ones carry on
    if student is None:
        return None

    if error_line.kind == "arithmetic":
        return check_arithmetic(student)

    ref_sympy, ref_kind = _reference_before_error(state)
    reference = parse(ref_sympy)
    if reference is None:
        # Nothing checkable before the error (a word problem whose first line
        # is wrong): compare with the diagnosis's own corrected line instead.
        corrected = parse(state.diagnosis.corrected_step_sympy) if state.diagnosis else None
        if corrected is None or not isinstance(corrected, sp.Equality):
            return None
        return follows(corrected, "equation", student, "equation")

    # Compare the text, not the parsed value: SymPy evaluates numbers while
    # parsing, so a correct numeric fix and the line before it are both "7/2".
    if _compact(ref_sympy) == _compact(assessment.student_math_sympy):
        return None  # they just copied the line before, not a fix

    if assessment.student_math_kind == "arithmetic" or ref_kind == "expression":
        # A bare number ("is the answer 7/2?") has the right value but isn't a
        # rewrite of the line: counting it as a fix would confirm a guessed answer.
        if (_is_bare_number(_last_item_text(assessment.student_math_sympy))
                and _operator_count(error_line.sympy or "") > 0):
            return None
        return _same_value(reference, student)
    return follows(reference, ref_kind, student, assessment.student_math_kind)


def _statements(text: Optional[str]) -> list:
    """A student message can hold several maths statements in order, e.g.
    "2x(x - 3) = 0, so x = 0 or x = 3" arrives as a tuple (working, answer).
    A list is NOT split: [Eq(x, 0), Eq(x, 3)] is one statement of alternatives."""
    parsed = parse_chain(text)
    if parsed is None and text and "," in text:  # plain "x=0, x=3"
        parts = [parse_chain(part) for part in _split_top_level(text)]
        if parts and all(part is not None for part in parts):
            parsed = tuple(parts)
    if parsed is None:
        return []
    items = list(parsed) if isinstance(parsed, tuple) else [parsed]
    # "x = 0, x = 3" is one answer with two alternatives, not working-then-answer.
    if len(items) > 1 and all(isinstance(item, sp.Equality) and is_solved_form(item) for item in items):
        return [items]
    return items


def _split_top_level(text: str) -> list:
    parts, depth, start = [], 0, 0
    for i, ch in enumerate(text):
        if ch in "([":
            depth += 1
        elif ch in ")]":
            depth -= 1
        elif ch == "," and depth == 0:
            parts.append(text[start:i])
            start = i + 1
    parts.append(text[start:])
    return [part.strip() for part in parts if part.strip()]


def _compact(text: Optional[str]) -> str:
    return "".join((text or "").split())


def _items(obj) -> list:
    return list(obj) if isinstance(obj, (list, tuple)) else [obj]


def _same_value(reference, student) -> Optional[bool]:
    """A numeric chain like [1 + 3 - 1/2, 7/2] must be internally consistent,
    and its value must match the reference expression's value."""
    items = _items(student)
    if len(items) > 1 and check_arithmetic(items) is False:
        return False
    return follows(reference, "expression", items[-1], "expression")


def _operator_count(text: str) -> int:
    return sum(text.count(op) for op in "+-*/") - (1 if text.lstrip().startswith("-") else 0)


_BARE_NUMBER = re.compile(r"^\s*-?\s*\d+(\.\d+)?\s*(/\s*\d+(\.\d+)?)?\s*$")


def _is_bare_number(text: str) -> bool:
    """'7/2', '3.5', '-4': a final value with no working."""
    return bool(_BARE_NUMBER.match(text))


def _last_item_text(text: str) -> str:
    """The last top-level element of '[a, b, c]' or 'Eq(a, b)', or the text itself."""
    text = text.strip()
    if "=" in text and "==" not in text and not text.startswith(("Eq(", "[")):
        return text.rsplit("=", 1)[1]  # plain '1 + 3 - 1/2 = 7/2'
    if text.startswith("Eq(") and text.endswith(")"):
        text = "[" + text[3:-1] + "]"
    if not (text.startswith("[") and text.endswith("]")):
        return text
    depth, start = 0, 1
    for i, ch in enumerate(text[1:-1], start=1):
        if ch in "([":
            depth += 1
        elif ch in ")]":
            depth -= 1
        elif ch == "," and depth == 0:
            start = i + 1
    return text[start:-1]


def _solved_value(item):
    """'h = 10*sqrt(3)' answers a numeric question with the value on the right."""
    if isinstance(item, sp.Equality) and isinstance(item.lhs, sp.Symbol) and not item.rhs.free_symbols:
        return item.rhs
    return item


def _numeric_final(final_text: str, final, student_text: str, student) -> Optional[bool]:
    """A numeric final answer counts only once it's simplified as far as the
    reference: '2(1/2) + 3 - 1/2' equals 7/2 but is still a step, not the answer."""
    items = [_solved_value(item) for item in _items(student)]
    if len(items) > 1 and check_arithmetic(items) is False:
        return False
    if check_arithmetic([final, items[-1]]) is not True:
        return False
    if _operator_count(_last_item_text(student_text)) > _operator_count(final_text):
        return None  # right value, but not simplified yet
    return True


def verify_final(state: SessionState, assessment: Assessment) -> Optional[bool]:
    if not state.reference or not state.reference.final_sympy:
        return None
    final = parse(state.reference.final_sympy)
    statements = _statements(assessment.student_math_sympy)
    student = statements[-1] if statements else None  # their answer is the last statement
    if final is None or student is None:
        return None

    final_kind = state.reference.final_kind
    if final_kind == "arithmetic":
        return _numeric_final(state.reference.final_sympy, final, assessment.student_math_sympy, student)
    if not is_solved_form(student, assessment.student_math_kind):
        return None
    return follows(final, final_kind, student, assessment.student_math_kind)


def fix_checkable(state: SessionState) -> bool:
    """Could SymPy possibly verify a rewrite of the error line? If not, a
    "correct" label from the assessor is trusted as-is (there was nothing for
    SymPy to check); see state_machine._effective_fix_label."""
    line_no = state.location.line if state.location else None
    if not line_no or line_no > len(state.transcript.lines):
        return False
    line = state.transcript.lines[line_no - 1]
    return bool(line.sympy) and line.kind != "reasoning"


def final_checkable(state: SessionState) -> bool:
    """Could SymPy possibly verify the final answer? Mirrors fix_checkable
    for the finish phase."""
    reference = state.reference
    return bool(reference and reference.final_sympy and reference.final_kind != "reasoning")


def _chain_holds(state: SessionState, steps: list) -> bool:
    """Every intermediate statement must follow from the question (equations)
    so a wrong step can't be hidden in front of a right final answer."""
    question = parse(state.transcript.question_sympy)
    kind = state.transcript.question_kind
    for step in steps:
        if question is not None and follows(question, kind, step, "equation") is False:
            return False
    return True


def verify_progress(state: SessionState, assessment: Assessment) -> Optional[str]:
    """Where is the student now, mid-finish? "final" (reached and verified the
    final answer), "valid_step" (a correct step, but not the final answer yet),
    "wrong" (a parseable step that does not follow), or None (no maths to
    check - the AI's label stands). On "valid_step" the caller (service.py)
    should remember the line as the new last_good_sympy/kind, so the next
    check in this phase builds on it rather than on the question."""
    statements = _statements(assessment.student_math_sympy)
    if not statements:
        return None
    student = statements[-1]

    if verify_final(state, assessment) is True and _chain_holds(state, statements[:-1]):
        return "final"

    if state.last_good_sympy:
        baseline_sympy, baseline_kind = state.last_good_sympy, state.last_good_kind
    else:
        baseline_sympy, baseline_kind = state.transcript.question_sympy, state.transcript.question_kind
    baseline = parse(baseline_sympy)
    if baseline is None:
        return None

    kind = assessment.student_math_kind
    if kind == "arithmetic" or baseline_kind == "expression":
        result = _same_value(baseline, student)
    else:
        result = follows(baseline, baseline_kind, student, kind)

    if result is True:
        return "valid_step"
    if result is False:
        return "wrong"
    return None

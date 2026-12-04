"""Call A: label the student's message (correct / incorrect / confused / ...).

A light, text-only model call every turn, so it has to be cheap and fast;
verification.py (SymPy) is what actually decides correctness.
"""

from ..llm.client import generate_json
from ..models import Assessment, SessionState

VALID_LABELS = {"correct", "progress", "incorrect", "confused", "question", "off_topic", "wants_answer"}
VALID_KINDS = {"equation", "system", "expression", "arithmetic", "reasoning"}

GOALS = {
    "fix_line": "rewrite line {n} correctly",
    "finish": "reach the correct final answer",
    "explain": "explain their working",
}


def _error_line_text(state: SessionState) -> str:
    line_no = state.location.line if state.location else None
    if not line_no:
        return "none"
    written = state.transcript.lines[line_no - 1].written
    return f"line {line_no}: {written}"


def _goal(state: SessionState) -> str:
    line_no = state.location.line if state.location else None
    template = GOALS.get(state.phase, "respond helpfully")
    return template.format(n=line_no) if line_no else template


def _last_tutor_message(state: SessionState) -> str:
    for item in reversed(state.history):
        if item.role == "tutor":
            return item.text
    return "(none yet)"


def assess(state: SessionState, message: str) -> Assessment:
    variables = {
        "question": state.transcript.question_text,
        "error_line": _error_line_text(state),
        "error_description": state.diagnosis.error_description if state.diagnosis else "",
        "goal": _goal(state),
        "last_tutor": _last_tutor_message(state),
        "student": message,
    }
    data = generate_json("assess", variables, light=True)

    label = data.get("label")
    kind = data.get("student_math_kind")
    return Assessment(
        label=label if label in VALID_LABELS else "confused",
        student_math_sympy=data.get("student_math_sympy"),
        student_math_kind=kind if kind in VALID_KINDS else "reasoning",
        note=str(data.get("note") or ""),
    )

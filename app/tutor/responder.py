"""Call B: write the tutor's reply. The state machine decided *what* to do
(the Directive); this call decides *how to say it*.
"""

from typing import List, Optional

from ..llm.client import generate_json
from ..models import Directive, Plan, SessionState, TaggedImage, TutorReply
from .ladder import FINISH_LEVELS, LEVELS
from .state_machine import SITUATIONS

SYMPY_MARK = {True: "✓", False: "✗", None: "?"}
HISTORY_TURNS = 6
# Spelled out per language: a bare "Hindi" was answered in Roman-script Hinglish.
LANGUAGE_INSTRUCTIONS = {
    "English": "English",
    "Hindi": ("Hindi, written ONLY in Devanagari script, e.g. 'बहुत बढ़िया! अब लाइन 2 को ध्यान से देखो।' "
              "Never write Hindi words in Roman/Latin letters (not 'bahut badhiya'). Maths stays in standard notation"),
    "Hinglish": ("Hinglish: Hindi words written in Roman letters mixed with English, the way Indian students "
                 "text, e.g. 'Bahut badhiya! Ab line 2 ko dhyaan se dekho.'"),
}
# The one-line rule to remember belongs at the end, once the student has solved it.
TAKEAWAY_SITUATIONS = {"solved"}


def _prev_label(n: int) -> str:
    return "the question" if n == 1 else str(n - 1)


def _fill(text: str, n: Optional[int]) -> str:
    if n is None:
        return text.replace("{n-1}", "the question").replace("{n}", "the step in question")
    return text.replace("{n-1}", _prev_label(n)).replace("{n}", str(n))


def _format_lines(state: SessionState) -> str:
    rows = []
    for line in state.transcript.lines:
        mark = SYMPY_MARK[line.sympy_ok]
        rows.append(f"{mark} {line.index}. {line.written}")
    return "\n".join(rows)


def _format_history(state: SessionState) -> str:
    recent = state.history[-HISTORY_TURNS:]
    if not recent:
        return "(none yet)"
    return "\n".join(f"{'Tutor' if item.role == 'tutor' else 'Student'}: {item.text}" for item in recent)


def _format_reference(state: SessionState) -> str:
    if not state.reference or not state.reference.steps:
        return "(none)"
    return "\n".join(f"{i}. {step}" for i, step in enumerate(state.reference.steps, start=1))


def _student_progress(state: SessionState, error_line_no: Optional[int], phase: str) -> str:
    if phase == "fix_line":
        return f"Still working on fixing line {error_line_no or '-'}."
    if state.last_good_text:
        return f"Their latest correct line: {state.last_good_text}"
    return "(not started)"


def _reply_images(state: SessionState) -> List[TaggedImage]:
    images = [img for img in state.images if img.role == "working"]
    if state.transcript.has_diagram and state.transcript.question_source == "photo":
        question_image = next((img for img in state.images if img.id == "q"), None)
        if question_image:
            images.append(question_image)
    return images


def respond(state: SessionState, directive: Directive, student_message: Optional[str],
           extra: str = "") -> TutorReply:
    error_line_no = state.location.line if state.location and state.location.line else None
    error_line = state.transcript.lines[error_line_no - 1].written if error_line_no else "(no error found)"
    level = (FINISH_LEVELS if directive.phase == "finish" else LEVELS)[directive.level]
    diagnosis = state.diagnosis

    no_error = bool(state.location and state.location.mode == "no_error")
    corrected_step = "(hidden: you must not reveal it)"
    if directive.allow_corrected_step and diagnosis and diagnosis.corrected_step:
        corrected_step = diagnosis.corrected_step

    variables = {
        "language": LANGUAGE_INSTRUCTIONS.get(state.language, state.language),
        "question": state.transcript.question_text,
        "lines": _format_lines(state),
        "error_line_no": str(error_line_no) if error_line_no else "-",
        "error_line": error_line,
        "error_description": ("Nothing: every line is correct (checked)." if no_error
                              else diagnosis.error_description if diagnosis else ""),
        "correct_so_far": diagnosis.correct_so_far if diagnosis else "",
        "corrected_step": corrected_step,
        "takeaway": ((state.takeaway_display or diagnosis.takeaway)
                     if diagnosis and directive.situation in TAKEAWAY_SITUATIONS
                     else "(not yet: the rule is saved for the very end, do not state any general rule now)"),
        "level_name": level.name,
        "level_instruction": _fill(level.instruction, error_line_no),
        "situation_instruction": _fill(SITUATIONS[directive.situation], error_line_no),
        "history": _format_history(state),
        "student_message": student_message if student_message else "(none: this is your opening message)",
        "student_question": state.student_question or "none",
        "reference_steps": _format_reference(state),
        "student_progress": _student_progress(state, error_line_no, directive.phase),
        "extra": extra,
    }

    data = generate_json("reply", variables, images=_reply_images(state) or None)

    plan_data = data.get("plan") or {}
    plan = Plan(
        error_type=str(plan_data.get("error_type") or ""),
        strategy=str(plan_data.get("strategy") or ""),
        intention=str(plan_data.get("intention") or ""),
    )
    message = str(data.get("message") or "Let's take another careful look at this together.")
    return TutorReply(plan=plan, message=message)

"""Orchestration for the API layer: upload -> confirm -> turn -> teacher view.

Keeps main.py a thin set of routes; all the sequencing and llm_calls counting
lives here. See BUILD_PLAN 3.9.
"""

import uuid
from concurrent.futures import ThreadPoolExecutor
from typing import Dict, List, Optional, Tuple

from .config import settings
from .image_prep import prepare_images
from .llm.client import record_calls
from .models import Directive, HistoryItem, Language, QuestionMode, SessionState, TutorReply
from .pipeline.analyse import analyse
from .pipeline.solver import solve
from .pipeline.transcriber import transcribe
from .session import store
from .tutor import spot as spot_messages
from .tutor.assessor import assess
from .tutor.leak_guard import FALLBACK, LEVEL_FALLBACK_EN, find_leak
from .tutor.responder import respond
from .tutor.translate import translate_takeaway
from .tutor.state_machine import next_turn, spot_guess, start
from .tutor.verification import final_checkable, fix_checkable, verify_fix, verify_progress

_executor = ThreadPoolExecutor(max_workers=4)
MAX_LEAK_RETRIES = 2


class SessionNotFound(Exception):
    pass


def _get_or_raise(session_id: str) -> SessionState:
    state = store.get(session_id)
    if state is None:
        raise SessionNotFound(session_id)
    return state


def _tag_stage(log: List[dict], stage: str) -> List[dict]:
    for entry in log:
        entry["stage"] = stage
    return log


def _merge_calls(state: SessionState, log: List[dict]) -> None:
    state.calls.extend(log)
    state.llm_calls = sum(1 for call in state.calls if not call["cached"])


def upload(question_mode: QuestionMode, language: Language, question_photo: Optional[bytes],
          question_text: Optional[str], working_photos, student_question: Optional[str] = None) -> SessionState:
    images = prepare_images(question_photo, working_photos)

    with record_calls() as log:
        transcript = transcribe(images, question_mode, question_text)

    state = SessionState(
        id=str(uuid.uuid4()), language=language, mode=question_mode, images=images,
        student_question=student_question, transcript=transcript, phase="awaiting_confirm",
    )
    _merge_calls(state, _tag_stage(log, "upload"))
    store.create(state)

    def _solve_job():
        # runs on another thread, where the record_calls contextvar does not
        # propagate from here - so the job keeps its own log and hands it back.
        with record_calls() as solve_log:
            reference = solve(transcript, images)
        return reference, list(solve_log)

    future = _executor.submit(_solve_job)
    store.set_solve_future(state.id, future)
    store.save(state)
    return state


def _fallback_message(language: Language, line_no: Optional[int], phase: str = "fix_line", level: int = 0) -> str:
    n = line_no or 0
    prev = "the question" if n <= 1 else str(n - 1)
    template = FALLBACK[language]
    if language == "English":
        template = LEVEL_FALLBACK_EN.get((phase, level), template)
    return template.replace("{n-1}", prev).replace("{n}", str(n) if n else "the step")


def _student_written_text(state: SessionState, student_message: Optional[str]) -> str:
    """Everything the student has written themselves: their transcribed lines
    plus their chat messages so far, including the one being answered right
    now (which, mid-turn, is not in state.history yet)."""
    parts = [line.written for line in state.transcript.lines]
    parts += [item.text for item in state.history if item.role == "student"]
    if student_message:
        parts.append(student_message)
    return " ".join(parts)


def _guarded_reply(state: SessionState, directive, reply: TutorReply,
                   student_message: Optional[str], phase: str) -> TutorReply:
    """Regenerate up to MAX_LEAK_RETRIES times on a leaked answer, then fall back to a safe nudge."""
    student_text = _student_written_text(state, student_message)
    for _ in range(MAX_LEAK_RETRIES):
        leak = find_leak(reply.message, state.reference, state.diagnosis,
                         directive.allow_corrected_step, phase, student_text)
        if leak is None:
            return reply
        extra = (f"Your previous draft revealed '{leak}'. Rewrite it without writing that. "
                "If you need to mention a value of the unknown, describe it in words "
                "(e.g. 'when x is zero') and don't say whether it is a solution. "
                "If you used a worked example, change its variable letter and numbers.")
        reply = respond(state, directive, student_message, extra=extra)

    if find_leak(reply.message, state.reference, state.diagnosis,
                 directive.allow_corrected_step, phase, student_text) is None:
        return reply
    line_no = state.location.line if state.location else None
    return TutorReply(plan=reply.plan, message=_fallback_message(state.language, line_no, directive.phase, directive.level))


def confirm(session_id: str, question_text: Optional[str], edited_lines: Dict[int, str]) -> SessionState:
    state = _get_or_raise(session_id)
    if state.phase != "awaiting_confirm":
        raise ValueError("This session has already been confirmed.")

    transcript = state.transcript.model_copy(deep=True)
    question_edited = bool(question_text) and question_text.strip() != transcript.question_text.strip()
    if question_text is not None:
        transcript.question_text = question_text.strip()

    edited_indices = set()
    by_index = {line.index: line for line in transcript.lines}
    for index, written in edited_lines.items():
        line = by_index.get(index)
        if line is None or written is None:
            continue
        new_text = written.strip()
        if new_text and new_text != line.written.strip():
            line.written = new_text
            edited_indices.add(index)

    future = store.pop_solve_future(session_id)
    reference = None
    solve_log: List[dict] = []
    if not question_edited and future is not None:
        try:
            reference, solve_log = future.result()
        except Exception:
            reference = None  # fall back to re-solving inside analyse()
    _merge_calls(state, _tag_stage(solve_log, "upload"))  # the solve call was made during upload

    with record_calls() as log:
        analysis = analyse(transcript, state.images, reference=reference,
                           edited_indices=edited_indices, question_edited=question_edited)

        state.transcript = analysis.transcript
        state.reference = analysis.reference
        state.diagnosis = analysis.diagnosis
        state.location = analysis.location

        phase, level, directive = start(state.location, settings.spot_first)

        if phase == "spot":
            # Pure code, no AI call: finding your own mistake is the point.
            message, plan = spot_messages.prompt(state.language), None
        else:
            reply = respond(state, directive, student_message=None)
            reply = _guarded_reply(state, directive, reply, student_message=None, phase=phase)
            message, plan = reply.message, reply.plan
    _merge_calls(state, _tag_stage(log, "confirm"))

    state.phase, state.ladder_level = phase, level
    state.history.append(HistoryItem(role="tutor", text=message, level=level, plan=plan))
    store.save(state)
    return state


def spot(session_id: str, line: Optional[int]) -> Tuple[SessionState, HistoryItem, str]:
    """The student's guess at the broken line, before it is revealed (see
    tutor/state_machine.spot_guess and tutor/spot.py for the templates)."""
    state = _get_or_raise(session_id)
    if state.phase != "spot":
        raise ValueError("This session isn't waiting for a line guess.")
    if line is not None and not (1 <= line <= len(state.transcript.lines)):
        raise ValueError(f"Line {line} isn't one of the working lines.")

    error_line = state.location.line if state.location else None
    result, new_phase, new_attempts = spot_guess(error_line, line, state.spot_attempts)
    student_item = HistoryItem(role="student", text=spot_messages.guess_text(state.language, line),
                               label="spot_guess")

    if result == "try_again":
        tutor_item = HistoryItem(role="tutor",
                                 text=spot_messages.try_again_message(state.language, line, error_line))
        state.phase, state.spot_attempts = new_phase, new_attempts
        state.history.append(student_item)
        state.history.append(tutor_item)
        store.save(state)
        return state, tutor_item, result

    # found or revealed: the AI takes over from here, same as the ordinary opening.
    situation = "spotted" if result == "found" else "opening"
    directive = Directive(level=0, phase=new_phase, situation=situation, allow_corrected_step=False)
    with record_calls() as log:
        reply = respond(state, directive, student_message=None)
        reply = _guarded_reply(state, directive, reply, student_message=None, phase=new_phase)
    _merge_calls(state, _tag_stage(log, "spot"))

    message = reply.message
    if result == "revealed" and line is not None:  # a second wrong guess: acknowledge it first
        message = spot_messages.reveal_after_miss(state.language, error_line) + message
    state.phase, state.ladder_level, state.spot_attempts = new_phase, 0, new_attempts
    tutor_item = HistoryItem(role="tutor", text=message, level=0, plan=reply.plan)
    state.history.append(student_item)
    state.history.append(tutor_item)
    store.save(state)
    return state, tutor_item, result


def turn(session_id: str, message: str) -> Tuple[SessionState, HistoryItem]:
    state = _get_or_raise(session_id)
    if state.phase == "awaiting_confirm":
        raise ValueError("Please confirm your working first.")
    if state.phase == "spot":
        raise ValueError("Tap the line you think went wrong first.")

    if state.phase == "done":
        state.history.append(HistoryItem(role="student", text=message))
        closing = HistoryItem(role="tutor", text="We're all done here. Start a new question whenever you're ready.")
        state.history.append(closing)
        store.save(state)
        return state, closing

    # Nothing is appended to history, and no phase/level is mutated, until every
    # AI call below has succeeded - so a turn that fails partway (e.g. assess
    # raises) and gets retried by the client never duplicates the student's
    # message or leaves the session half-advanced.
    turn_number = sum(1 for item in state.history if item.role == "student") + 1

    with record_calls() as log:
        assessment = assess(state, message)

        verified, progress = None, None
        if state.phase == "fix_line":
            verified = verify_fix(state, assessment)
        elif state.phase == "finish":
            progress = verify_progress(state, assessment)
            verified = {"final": True, "valid_step": True, "wrong": False}.get(progress)

        new_phase, new_level, new_stuck, directive = next_turn(
            state.phase, state.ladder_level, state.stuck_count, assessment, verified,
            fix_checkable(state), final_checkable(state), progress)

        # A SymPy-verified line (the fixed line, or a valid next step) becomes the
        # student's new starting point. Applied to a copy until the turn succeeds.
        progress_update = {}
        if (state.phase == "fix_line" and verified is True) or progress == "valid_step":
            progress_update = {"last_good_sympy": assessment.student_math_sympy,
                               "last_good_kind": assessment.student_math_kind,
                               "last_good_text": message}
        if directive.situation == "solved" and state.diagnosis:
            translated = translate_takeaway(state.diagnosis.takeaway, state.language)
            if translated:
                progress_update["takeaway_display"] = translated
        context = state.model_copy(update=progress_update)

        reply = respond(context, directive, student_message=message)
        reply = _guarded_reply(context, directive, reply, student_message=message, phase=new_phase)
    _merge_calls(state, _tag_stage(log, f"turn {turn_number}"))

    state.phase, state.ladder_level, state.stuck_count = new_phase, new_level, new_stuck
    for field, value in progress_update.items():
        setattr(state, field, value)

    student_item = HistoryItem(role="student", text=message, label=assessment.label,
                               level=new_level, verified=verified)
    tutor_item = HistoryItem(role="tutor", text=reply.message, level=new_level, plan=reply.plan)
    state.history.append(student_item)
    state.history.append(tutor_item)
    store.save(state)
    return state, tutor_item


def teacher_view(session_id: str) -> dict:
    state = _get_or_raise(session_id)
    return {
        "question": {
            "text": state.transcript.question_text,
            "source": state.transcript.question_source,
            "has_diagram": state.transcript.has_diagram,
        },
        "lines": [
            {"index": line.index, "written": line.written, "sympy": line.sympy,
            "kind": line.kind, "sympy_ok": line.sympy_ok}
            for line in state.transcript.lines
        ],
        "reference": {
            "final_answer": state.reference.final_answer, "steps": state.reference.steps,
        } if state.reference else None,
        "diagnosis": state.diagnosis.model_dump() if state.diagnosis else None,
        "location": state.location.model_dump() if state.location else None,
        "phase": state.phase,
        "level": state.ladder_level,
        "stuck_count": state.stuck_count,
        "spot_attempts": state.spot_attempts,
        "llm_calls": state.llm_calls,
        "calls": state.calls,
        "history": [
            {"role": h.role, "text": h.text, "label": h.label, "level": h.level,
            "verified": h.verified, "plan": h.plan.model_dump() if h.plan else None}
            for h in state.history
        ],
    }

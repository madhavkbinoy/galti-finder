"""Orchestration for the API layer: upload -> confirm -> turn -> teacher view.

Keeps main.py a thin set of routes; all the sequencing and llm_calls counting
lives here. See BUILD_PLAN 3.9.
"""

import uuid
from concurrent.futures import ThreadPoolExecutor
from typing import Dict, Optional, Tuple

from .image_prep import orient, prepare_images
from .models import HistoryItem, Language, QuestionMode, SessionState, TutorReply
from .pipeline.analyse import analyse
from .pipeline.solver import solve
from .pipeline.transcriber import transcribe
from .session import store
from .tutor.assessor import assess
from .tutor.leak_guard import FALLBACK, find_leak
from .tutor.responder import respond
from .tutor.state_machine import next_turn, start
from .tutor.verification import verify_final, verify_fix

_executor = ThreadPoolExecutor(max_workers=4)


class SessionNotFound(Exception):
    pass


def _get_or_raise(session_id: str) -> SessionState:
    state = store.get(session_id)
    if state is None:
        raise SessionNotFound(session_id)
    return state


def upload(question_mode: QuestionMode, language: Language, question_photo: Optional[bytes],
          question_text: Optional[str], working_photos, student_question: Optional[str] = None) -> SessionState:
    images = prepare_images(question_photo, working_photos)
    transcript = transcribe(images, question_mode, question_text)
    images, transcript = orient(images, transcript)

    state = SessionState(
        id=str(uuid.uuid4()), language=language, mode=question_mode, images=images,
        student_question=student_question, transcript=transcript, phase="awaiting_confirm", llm_calls=1,
    )
    store.create(state)

    future = _executor.submit(solve, transcript, images)
    store.set_solve_future(state.id, future)
    state.llm_calls += 1  # the solve call is made now, even though it resolves in the background
    store.save(state)
    return state


def _fallback_message(language: Language, line_no: Optional[int]) -> str:
    n = line_no or 0
    prev = "the question" if n <= 1 else str(n - 1)
    return FALLBACK[language].replace("{n-1}", prev).replace("{n}", str(n) if n else "the step")


def _guarded_reply(state: SessionState, directive, reply: TutorReply,
                   student_message: Optional[str]) -> TutorReply:
    """Regenerate once on a leaked answer, then fall back to a safe nudge."""
    leak = find_leak(reply.message, state.reference, state.diagnosis, directive.allow_corrected_step, state.phase)
    if leak is None:
        return reply

    extra = f"Your previous draft revealed '{leak}'. Rewrite it without revealing that."
    retry = respond(state, directive, student_message, extra=extra)
    state.llm_calls += 1

    still_leaking = find_leak(retry.message, state.reference, state.diagnosis,
                              directive.allow_corrected_step, state.phase)
    if still_leaking is None:
        return retry

    line_no = state.location.line if state.location else None
    return TutorReply(plan=retry.plan, message=_fallback_message(state.language, line_no))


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
    if not question_edited and future is not None:
        try:
            reference = future.result()
        except Exception:
            reference = None  # fall back to re-solving inside analyse()

    if reference is None:
        state.llm_calls += 1  # analyse() will call solve() itself

    analysis = analyse(transcript, state.images, reference=reference,
                       edited_indices=edited_indices, question_edited=question_edited)
    state.llm_calls += 1  # diagnose

    state.transcript = analysis.transcript
    state.reference = analysis.reference
    state.diagnosis = analysis.diagnosis
    state.location = analysis.location

    phase, level, directive = start(state.location)
    state.phase, state.ladder_level = phase, level

    reply = respond(state, directive, student_message=None)
    state.llm_calls += 1
    reply = _guarded_reply(state, directive, reply, student_message=None)

    state.history.append(HistoryItem(role="tutor", text=reply.message, level=level, plan=reply.plan))
    store.save(state)
    return state


def turn(session_id: str, message: str) -> Tuple[SessionState, HistoryItem]:
    state = _get_or_raise(session_id)
    if state.phase == "awaiting_confirm":
        raise ValueError("Please confirm your working first.")

    if state.phase == "done":
        state.history.append(HistoryItem(role="student", text=message))
        closing = HistoryItem(role="tutor", text="We're all done here. Start a new question whenever you're ready.")
        state.history.append(closing)
        store.save(state)
        return state, closing

    state.history.append(HistoryItem(role="student", text=message))

    assessment = assess(state, message)
    state.llm_calls += 1

    verified = None
    if state.phase == "fix_line":
        verified = verify_fix(state, assessment)
    elif state.phase == "finish":
        verified = verify_final(state, assessment)

    new_phase, new_level, new_stuck, directive = next_turn(
        state.phase, state.ladder_level, state.stuck_count, assessment, verified)
    state.phase, state.ladder_level, state.stuck_count = new_phase, new_level, new_stuck

    student_item = state.history[-1]
    student_item.label = assessment.label
    student_item.level = new_level
    student_item.verified = verified

    reply = respond(state, directive, student_message=message)
    state.llm_calls += 1
    reply = _guarded_reply(state, directive, reply, student_message=message)

    tutor_item = HistoryItem(role="tutor", text=reply.message, level=new_level, plan=reply.plan)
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
        "llm_calls": state.llm_calls,
        "history": [
            {"role": h.role, "text": h.text, "label": h.label, "level": h.level,
            "verified": h.verified, "plan": h.plan.model_dump() if h.plan else None}
            for h in state.history
        ],
    }

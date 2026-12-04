"""A deterministic stand-in for app.llm.client.generate_json, modelled on the
quadratic synthetic sample (2x^2 - 7x + 3 = 0, sign slip taking -1 out of a
bracket on line 2 - see HLD Appendix B).

Two consumers:
- tests/test_api.py (via tests/fakes.py, which re-exports from here) monkeypatches
  individual modules with `fake_generate_json`/`leaking_reply` so the whole API
  can be exercised with ZERO network calls (BUILD_PLAN "Phase 3 note (quota)").
- app/main.py calls `install_fake_llm()` at startup when GALTI_FAKE_LLM=1, so the
  real server (and therefore the frontend) can be clicked through with ZERO quota
  (BUILD_PLAN "Phase 4 addendum: fake AI mode"). The response does not depend on
  which photo was actually uploaded: every session gets this same canned
  quadratic transcript/solve/diagnosis, so both a "quick student" and a
  "confused student" chat flow are fully exercisable in the browser.

Each fake still logs to app.llm.client's call log (the same mechanism the real
generate_json uses) so that service.py's record_calls()/state.calls plumbing -
and therefore the teacher view's `calls` list - is exercised too, even though
no real model is ever called.
"""

from app.llm.client import _log_call

TRANSCRIBE_RESPONSE = {
    "readable": True,
    "question_text": "Solve by factorisation: 2x^2 - 7x + 3 = 0",
    "question_sympy": "Eq(2*x**2 - 7*x + 3, 0)",
    "question_kind": "equation",
    "has_diagram": False,
    "diagram_description": None,
    # box_2d values are hand-calibrated against samples/synthetic/quadratic_w1.jpg
    # (4 lines of handwriting, evenly spaced down the page) so the canvas overlay
    # in fake mode actually lands on the right line instead of a placeholder guess.
    "lines": [
        {"written": "2x^2 - 6x - x + 3 = 0", "kind": "equation", "sympy": "Eq(2*x**2 - 6*x - x + 3, 0)",
         "image_id": "w1", "box_2d": [110, 50, 230, 560], "is_question_restatement": False},
        {"written": "2x(x - 3) + 1(x - 3) = 0", "kind": "equation", "sympy": "Eq(2*x*(x - 3) + 1*(x - 3), 0)",
         "image_id": "w1", "box_2d": [290, 70, 410, 650], "is_question_restatement": False},
        {"written": "(2x + 1)(x - 3) = 0", "kind": "equation", "sympy": "Eq((2*x + 1)*(x - 3), 0)",
         "image_id": "w1", "box_2d": [460, 60, 580, 580], "is_question_restatement": False},
        {"written": "x = -1/2, x = 3", "kind": "equation", "sympy": "[Eq(x, -S(1)/2), Eq(x, 3)]",
         "image_id": "w1", "box_2d": [630, 50, 750, 470], "is_question_restatement": False},
    ],
}

SOLVE_RESPONSE = {
    "steps": [
        "2x^2 - 7x + 3 = 0",
        "2x^2 - 6x - x + 3 = 0",
        "2x(x - 3) - 1(x - 3) = 0",
        "(2x - 1)(x - 3) = 0",
        "x = 1/2 or x = 3",
    ],
    "final_answer": "x = 1/2, x = 3",
    "final_sympy": "[Eq(x, S(1)/2), Eq(x, 3)]",
    "final_kind": "equation",
    "answer_forms": ["x=1/2", "x=0.5", "x=3", "1/2and3"],
}

DIAGNOSE_RESPONSE = {
    "first_error_line": 2,
    "error_description": "When taking -1 out of -x + 3, wrote +1(x - 3) instead, flipping the sign.",
    "correct_so_far": "Splitting -7x into -6x and -x in line 1 is exactly right.",
    "understanding_type": "careless",
    "confidence": "high",
    "corrected_step": "2x(x - 3) - 1(x - 3) = 0",
    "corrected_step_sympy": "Eq(2*x*(x - 3) - 1*(x - 3), 0)",
    "takeaway": "Taking -1 out of a bracket flips the sign of every term inside.",
    "resympy": [],
    "question_sympy": None,
    "question_kind": None,
}


def _assess_response(variables):
    """Labels depend only on the student's free-text message, per the addendum:
    mentions of the real fix -> correct, "answer" -> wants_answer, "don't get" ->
    confused, a guessed wrong factor -> incorrect, anything else -> incorrect."""
    student = (variables.get("student") or "").lower()
    compact = student.replace(" ", "")

    if "answer" in student:
        return {"label": "wants_answer", "student_math_sympy": None, "student_math_kind": "reasoning",
                "note": "wants the final answer"}
    if ("don't get" in student or "dont get" in student
            or "don't understand" in student or "dont understand" in student):
        return {"label": "confused", "student_math_sympy": None, "student_math_kind": "reasoning",
                "note": "says they're lost"}
    if "-1(x-3)" in compact or "2x(x-3)-1" in compact:
        return {"label": "correct", "student_math_sympy": "Eq(2*x*(x - 3) - 1*(x - 3), 0)",
                "student_math_kind": "equation", "note": "fixed the sign"}
    if ("x=1/2" in compact or "x=0.5" in compact) and "x=3" in compact:
        return {"label": "correct", "student_math_sympy": "[Eq(x, S(1)/2), Eq(x, 3)]",
                "student_math_kind": "equation", "note": "reached the final answer"}
    if "(2x-1)(x-3)" in compact:
        return {"label": "progress", "student_math_sympy": "Eq((2*x - 1)*(x - 3), 0)",
                "student_math_kind": "equation", "note": "factorised correctly, not solved yet"}
    if student.strip() in ("yes", "yes.", "ok", "okay", "yeah"):
        return {"label": "progress", "student_math_sympy": None, "student_math_kind": "reasoning",
                "note": "agreed with the hint"}
    if "(x+3)" in compact:
        return {"label": "incorrect", "student_math_sympy": "Eq(x, -3)", "student_math_kind": "equation",
                "note": "guessed a factor"}
    if student.startswith("how") or student.rstrip().endswith("?"):
        return {"label": "question", "student_math_sympy": None, "student_math_kind": "reasoning",
                "note": "asked how to do the next step"}
    if "looks fine" in student or "looks right" in student or "checked it" in student:
        return {"label": "incorrect", "student_math_sympy": None, "student_math_kind": "reasoning",
                "note": "didn't find anything"}
    return {"label": "incorrect", "student_math_sympy": None, "student_math_kind": "reasoning",
            "note": "not quite there yet"}


def _reply_response(variables):
    """Varies the wording with the level/situation so a manual click-through in
    fake mode actually looks like it is escalating, rather than repeating the
    same sentence forever. None of this affects correctness: service.py decides
    phase/level/leak-guarding; this only writes the message text."""
    level_name = variables.get("level_name", "")
    error_line_no = variables.get("error_line_no", "-")
    corrected_step = variables.get("corrected_step", "")
    situation = variables.get("situation_instruction", "")
    takeaway = variables.get("takeaway") or "double-check the sign when you take a term out of a bracket."

    if variables.get("extra"):
        message = (f"Let's slow down and look at line {error_line_no} again, comparing it with the line "
                   "right before it. What is different between the two?")
    elif "found the broken line themselves" in situation:
        message = (f"Nice spotting - line {error_line_no} really is the one that broke, and finding that "
                   "yourself is half the battle. Now, what do you think went wrong there?")
    elif "Celebrate briefly" in situation:
        message = f"Nicely done reaching that final answer! Remember: {takeaway}"
    elif "ask them to finish the problem" in situation:
        message = (f"Good fix on line {error_line_no} - that's exactly the correction needed. "
                   "Carry it through to the end and tell me what you get.")
    elif "recheck their steps" in situation:
        message = "Not quite the final answer yet - recheck your steps after the corrected line."
    elif "refuse to give the final answer" in situation:
        message = (f"I can't just hand you the answer, but you're close. Look again at line {error_line_no} "
                   "- what happens if you multiply it back out?")
    elif corrected_step and corrected_step != "(hidden: you must not reveal it)":
        message = (f"At this point, line {error_line_no} should read $" + corrected_step + "$. "
                   "That's because taking $-1$ out of a bracket flips the sign of every term inside. "
                   "Can you carry that through to the end yourself?")
    else:
        message = (f"[{level_name}] Line {error_line_no} is circled on your page - compare it with the line "
                   "right before it. What do you get if you reverse that step?")

    return {"plan": {"error_type": "sign error", "strategy": "ask a question", "intention": "hint at the mistake"},
           "message": message}


def fake_generate_json(task, variables, images=None, light=False):
    _log_call(task, model="fake-model", seconds=0.0, cached=False, fallbacks=[])
    if task == "transcribe":
        return TRANSCRIBE_RESPONSE
    if task == "solve":
        return SOLVE_RESPONSE
    if task == "diagnose":
        return DIAGNOSE_RESPONSE
    if task == "assess":
        return _assess_response(variables)
    if task == "reply":
        return _reply_response(variables)
    if task == "translate":
        return {"text": f"[{variables.get('language', '')[:8]}] {variables.get('text', '')}"}
    raise ValueError(f"fake_generate_json: no canned response for task '{task}'")


def leaking_reply(task, variables, images=None, light=False):
    """A deliberately stubborn reply fake: leaks the answer every time, even
    on the leak-guard's regenerate attempt, to exercise the language fallback."""
    _log_call(task, model="fake-model", seconds=0.0, cached=False, fallbacks=[])
    return {"plan": {"error_type": "sign error", "strategy": "affirm", "intention": "signal solved"},
           "message": "Just so you know, x=1/2 and x=3 are the two solutions here."}


def install_fake_llm() -> None:
    """Monkeypatches app.llm.client.generate_json AND every module that already
    imported it by name (`from ..llm.client import generate_json`), since
    rebinding the name on app.llm.client alone would not affect modules that
    hold their own reference. Called once, at server startup, only when
    GALTI_FAKE_LLM=1 (see app/main.py)."""
    import app.llm.client as client
    import app.pipeline.diagnoser as diagnoser
    import app.pipeline.solver as solver
    import app.pipeline.transcriber as transcriber
    import app.tutor.assessor as assessor
    import app.tutor.responder as responder
    import app.tutor.translate as translate

    client.generate_json = fake_generate_json
    for module in (transcriber, solver, diagnoser, assessor, responder, translate):
        module.generate_json = fake_generate_json

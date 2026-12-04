"""A deterministic stand-in for app.llm.client.generate_json, modelled on the
quadratic synthetic sample (2x^2 - 7x + 3 = 0, sign slip taking -1 out of a
bracket on line 2 - see HLD Appendix B). Used by test_api.py so the whole API
can be exercised with ZERO network calls (BUILD_PLAN "Phase 3 note (quota)").

Each fake still logs to app.llm.client's call log (the same mechanism the real
generate_json uses) so that service.py's record_calls()/state.calls plumbing
is exercised too, even though no real model is ever called.
"""

from app.llm.client import _log_call

TRANSCRIBE_RESPONSE = {
    "readable": True,
    "question_text": "Solve by factorisation: 2x^2 - 7x + 3 = 0",
    "question_sympy": "Eq(2*x**2 - 7*x + 3, 0)",
    "question_kind": "equation",
    "has_diagram": False,
    "diagram_description": None,
    "rotations": {},
    "lines": [
        {"written": "2x^2 - 6x - x + 3 = 0", "kind": "equation", "sympy": "Eq(2*x**2 - 6*x - x + 3, 0)",
         "image_id": "w1", "box_2d": [100, 100, 180, 500], "is_question_restatement": False},
        {"written": "2x(x - 3) + 1(x - 3) = 0", "kind": "equation", "sympy": "Eq(2*x*(x - 3) + 1*(x - 3), 0)",
         "image_id": "w1", "box_2d": [200, 100, 280, 500], "is_question_restatement": False},
        {"written": "(2x + 1)(x - 3) = 0", "kind": "equation", "sympy": "Eq((2*x + 1)*(x - 3), 0)",
         "image_id": "w1", "box_2d": [300, 100, 380, 500], "is_question_restatement": False},
        {"written": "x = -1/2, x = 3", "kind": "equation", "sympy": "[Eq(x, -S(1)/2), Eq(x, 3)]",
         "image_id": "w1", "box_2d": [400, 100, 480, 500], "is_question_restatement": False},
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
    student = (variables.get("student") or "").lower()
    compact = student.replace(" ", "")

    if "tell me the answer" in student or "just tell" in student:
        return {"label": "wants_answer", "student_math_sympy": None, "student_math_kind": "reasoning",
                "note": "wants the final answer"}
    if "don't understand" in student or "dont understand" in student:
        return {"label": "confused", "student_math_sympy": None, "student_math_kind": "reasoning",
                "note": "says they're lost"}
    if "2x(x-3)-1(x-3)" in compact:
        return {"label": "correct", "student_math_sympy": "Eq(2*x*(x - 3) - 1*(x - 3), 0)",
                "student_math_kind": "equation", "note": "fixed the sign"}
    if "x=1/2" in compact and "x=3" in compact:
        return {"label": "correct", "student_math_sympy": "[Eq(x, S(1)/2), Eq(x, 3)]",
                "student_math_kind": "equation", "note": "reached the final answer"}
    if "(x+3)" in compact:
        return {"label": "incorrect", "student_math_sympy": "Eq(x, -3)", "student_math_kind": "equation",
                "note": "guessed a factor"}
    if "looks fine" in student or "looks right" in student or "checked it" in student:
        return {"label": "incorrect", "student_math_sympy": None, "student_math_kind": "reasoning",
                "note": "didn't find anything"}
    return {"label": "question", "student_math_sympy": None, "student_math_kind": "reasoning",
            "note": "asked something"}


def _reply_response(variables):
    message = ("Line 2 is circled on your page - try comparing it with line 1. "
              "What do you get if you multiply it back out?")
    if variables.get("extra"):
        message = "Let's slow down: look closely at line 2 again and compare it with the line before it."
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
    raise ValueError(f"fake_generate_json: no canned response for task '{task}'")


def leaking_reply(task, variables, images=None, light=False):
    """A deliberately stubborn reply fake: leaks the answer every time, even
    on the leak-guard's regenerate attempt, to exercise the language fallback."""
    _log_call(task, model="fake-model", seconds=0.0, cached=False, fallbacks=[])
    return {"plan": {"error_type": "sign error", "strategy": "affirm", "intention": "signal solved"},
           "message": "Just so you know, x=1/2 and x=3 are the two solutions here."}

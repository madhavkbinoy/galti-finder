from app.models import Diagnosis, Line, Transcript
from app.pipeline.locator import locate


def _transcript(n: int) -> Transcript:
    lines = [Line(index=i, written=f"line {i}", image_id="w1", box_2d=[i, i, i + 10, i + 10]) for i in range(1, n + 1)]
    return Transcript(question_text="Q", question_source="photo", lines=lines)


def _diagnosis(first_error_line=-1, confidence="medium") -> Diagnosis:
    return Diagnosis(first_error_line=first_error_line, confidence=confidence)


def test_row1_no_error_from_either_source():
    loc = locate(_transcript(3), [True, True, True], _diagnosis(-1, confidence="medium"))
    assert loc.mode == "no_error" and loc.source == "none" and loc.line is None and loc.confident is True


def test_row1_no_error_low_ai_confidence_is_not_confident():
    loc = locate(_transcript(3), [True, True, True], _diagnosis(-1, confidence="low"))
    assert loc.mode == "no_error" and loc.confident is False


def test_row2_sympy_and_ai_agree():
    loc = locate(_transcript(3), [True, False, None], _diagnosis(2, confidence="medium"))
    assert loc.line == 2 and loc.source == "agree" and loc.confident is True and loc.mode == "tutor"
    assert loc.image_id == "w1" and loc.box_2d == [2, 2, 12, 12]


def test_row3_ai_earlier_than_sympy_on_unchecked_line_high_confidence():
    # sympy only catches line 3; AI flags line 2 (status None, i.e. sympy couldn't check it)
    loc = locate(_transcript(3), [True, None, False], _diagnosis(2, confidence="high"))
    assert loc.line == 2 and loc.source == "ai" and loc.confident is True and loc.mode == "tutor"


def test_row3_ai_earlier_but_low_confidence_is_ask_to_explain():
    loc = locate(_transcript(3), [True, None, False], _diagnosis(2, confidence="medium"))
    assert loc.line == 2 and loc.source == "ai" and loc.confident is False and loc.mode == "ask_to_explain"


def test_row4_ai_later_than_sympy_falls_back_to_sympy():
    loc = locate(_transcript(3), [True, False, None], _diagnosis(3, confidence="high"))
    assert loc.line == 2 and loc.source == "sympy" and loc.confident is True and loc.mode == "tutor"


def test_row4_ai_earlier_but_on_a_sympy_verified_line_falls_back_to_sympy():
    # AI says line 1 is wrong, but sympy verified line 1 (True) and flags line 2 instead
    loc = locate(_transcript(3), [True, False, None], _diagnosis(1, confidence="high"))
    assert loc.line == 2 and loc.source == "sympy" and loc.confident is True and loc.mode == "tutor"


def test_row5_sympy_error_but_ai_says_no_error_is_conflict():
    loc = locate(_transcript(3), [True, False, None], _diagnosis(-1, confidence="high"))
    assert loc.line == 2 and loc.source == "sympy" and loc.confident is False and loc.mode == "ask_to_explain"


def test_row6_ai_flags_a_sympy_verified_line():
    loc = locate(_transcript(3), [True, True, True], _diagnosis(2, confidence="high"))
    assert loc.line == 2 and loc.source == "ai" and loc.confident is False and loc.mode == "ask_to_explain"


def test_row7_ai_only_high_confidence():
    loc = locate(_transcript(3), [True, None, None], _diagnosis(2, confidence="high"))
    assert loc.line == 2 and loc.source == "ai" and loc.confident is True and loc.mode == "tutor"


def test_row7_ai_only_low_confidence_is_ask_to_explain():
    loc = locate(_transcript(3), [True, None, None], _diagnosis(2, confidence="medium"))
    assert loc.line == 2 and loc.source == "ai" and loc.confident is False and loc.mode == "ask_to_explain"

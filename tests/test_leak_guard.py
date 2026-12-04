from app.models import Diagnosis, Reference
from app.tutor.leak_guard import find_leak, normalise


def _reference(answer_forms):
    return Reference(final_answer="x = 1/2, x = 3", answer_forms=answer_forms)


def test_normalise_handles_unicode_minus_and_operators():
    assert normalise("x − 3") == "x-3"
    assert normalise("22 × 7 ÷ 2") == "22*7/2"


def test_normalise_strips_dollars_braces_backslashes_and_spaces():
    assert normalise("$\\frac{1}{2}$") == "frac12"


def test_leak_detected_when_answer_form_appears():
    ref = _reference(["x=1/2", "x=3"])
    leak = find_leak("So x=1/2 is one of the solutions.", ref, None, False, "fix_line")
    assert leak == "x=1/2"


def test_short_pure_digit_forms_are_skipped():
    ref = _reference(["3"])  # too short/common, would false-hit on "line 3"
    assert find_leak("Take another look at line 3.", ref, None, False, "fix_line") is None


def test_longer_numeric_forms_still_match():
    ref = _reference(["154"])
    assert find_leak("Is the answer 154 maybe?", ref, None, False, "fix_line") == "154"


def test_corrected_step_leak_only_checked_when_not_allowed():
    diagnosis = Diagnosis(corrected_step="2x(x - 3) - 1(x - 3) = 0")
    ref = _reference([])
    message = "Try writing 2x(x - 3) - 1(x - 3) = 0 next."
    assert find_leak(message, ref, diagnosis, False, "fix_line") == diagnosis.corrected_step
    assert find_leak(message, ref, diagnosis, True, "fix_line") is None


def test_short_corrected_step_is_not_flagged():
    diagnosis = Diagnosis(corrected_step="x=3")  # under 5 normalised chars
    ref = _reference([])
    assert find_leak("so x=3", ref, diagnosis, False, "fix_line") is None


def test_phase_done_skips_the_check_entirely():
    ref = _reference(["x=1/2"])
    assert find_leak("The answer is x=1/2!", ref, None, True, "done") is None


def test_unicode_minus_in_the_message_matches_a_plain_minus_answer_form():
    ref = _reference(["x=-1/2"])
    leak = find_leak("So x=−1/2 works.", ref, None, False, "fix_line")
    assert leak == "x=-1/2"


def test_no_leak_when_nothing_matches():
    ref = _reference(["x=1/2", "x=3"])
    assert find_leak("Try comparing line 2 with line 1 again.", ref, None, False, "fix_line") is None


# --- student already wrote it themselves: not a leak ------------------------

def test_answer_form_the_student_already_wrote_is_not_a_leak():
    # the real Q2 student wrote "x = 3" themselves (half of x = 0, x = 3); the
    # tutor quoting it back must not trip the guard.
    ref = _reference(["x=3", "x=0"])
    leak = find_leak("Good, so x=3 is one of the solutions.", ref, None, False, "fix_line",
                     student_text="x = 3")
    assert leak is None


def test_answer_form_absent_from_student_work_is_still_caught():
    ref = _reference(["x=3", "x=0"])
    leak = find_leak("Good, so x=3 is one of the solutions.", ref, None, False, "fix_line",
                     student_text="x = 5")
    assert leak == "x=3"


def test_corrected_step_leak_ignored_when_student_wrote_it_themselves():
    diagnosis = Diagnosis(corrected_step="2x(x - 3) - 1(x - 3) = 0")
    ref = _reference([])
    message = "Nice, 2x(x - 3) - 1(x - 3) = 0 is exactly right."
    leak = find_leak(message, ref, diagnosis, False, "fix_line",
                     student_text="2x(x-3) - 1(x-3) = 0")
    assert leak is None

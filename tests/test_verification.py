from app.models import Assessment, Diagnosis, ErrorLocation, Line, Reference, SessionState, Transcript
from app.tutor.verification import verify_final, verify_fix


def _state(lines, location_line, question_sympy=None, question_kind="reasoning", reference=None) -> SessionState:
    transcript = Transcript(question_text="Q", question_source="photo", lines=lines,
                            question_sympy=question_sympy, question_kind=question_kind)
    location = ErrorLocation(line=location_line, mode="tutor") if location_line else ErrorLocation(mode="no_error")
    return SessionState(id="s1", mode="photo", images=[], transcript=transcript,
                        reference=reference, diagnosis=Diagnosis(), location=location)


def _assess(sympy, kind="equation") -> Assessment:
    return Assessment(label="incorrect", student_math_sympy=sympy, student_math_kind=kind)


# --- verify_fix --------------------------------------------------------------

def test_verify_fix_correct_rewrite_passes():
    lines = [
        Line(index=1, written="2x^2-6x-x+3=0", sympy="Eq(2*x**2-6*x-x+3,0)", kind="equation", image_id="w1"),
        Line(index=2, written="2x(x-3)+1(x-3)=0", sympy="Eq(2*x*(x-3)+1*(x-3),0)", kind="equation", image_id="w1"),
    ]
    state = _state(lines, location_line=2)
    fixed = _assess("Eq(2*x*(x-3) - 1*(x-3), 0)")
    assert verify_fix(state, fixed) is True


def test_verify_fix_incorrect_rewrite_fails():
    lines = [
        Line(index=1, written="2x^2-6x-x+3=0", sympy="Eq(2*x**2-6*x-x+3,0)", kind="equation", image_id="w1"),
        Line(index=2, written="2x(x-3)+1(x-3)=0", sympy="Eq(2*x*(x-3)+1*(x-3),0)", kind="equation", image_id="w1"),
    ]
    state = _state(lines, location_line=2)
    still_wrong = _assess("Eq(2*x*(x-3) + 1*(x+3), 0)")
    assert verify_fix(state, still_wrong) is False


def test_verify_fix_copy_of_previous_line_is_none():
    lines = [
        Line(index=1, written="2x^2-6x-x+3=0", sympy="Eq(2*x**2-6*x-x+3,0)", kind="equation", image_id="w1"),
        Line(index=2, written="2x(x-3)+1(x-3)=0", sympy="Eq(2*x*(x-3)+1*(x-3),0)", kind="equation", image_id="w1"),
    ]
    state = _state(lines, location_line=2)
    copied = _assess("Eq(2*x**2-6*x-x+3,0)")  # literally the line before, not an attempt
    assert verify_fix(state, copied) is None


def test_verify_fix_unparseable_student_math_is_none():
    lines = [Line(index=1, written="x=1", sympy="Eq(x,1)", kind="equation", image_id="w1")]
    state = _state(lines, location_line=1, question_sympy="Eq(x,1)", question_kind="equation")
    assert verify_fix(state, _assess(None)) is None


def test_verify_fix_falls_back_to_question_when_error_is_line_one():
    lines = [Line(index=1, written="x+1=4", sympy="Eq(x+1,4)", kind="equation", image_id="w1")]
    state = _state(lines, location_line=1, question_sympy="Eq(x+1,3)", question_kind="equation")
    # a fix equivalent to the question's own equation should verify True
    assert verify_fix(state, _assess("Eq(x, 3-1)")) is True


def test_verify_fix_returns_none_with_no_reference_at_all():
    lines = [Line(index=1, written="x+1=4", sympy="Eq(x+1,4)", kind="equation", image_id="w1")]
    state = _state(lines, location_line=1)  # no question sympy either
    assert verify_fix(state, _assess("Eq(x, 2)")) is None


def test_verify_fix_arithmetic_line_uses_check_arithmetic():
    lines = [
        Line(index=1, written="Area = pi r^2", sympy="pi*r**2", kind="expression", image_id="w1"),
        Line(index=2, written="= 22/7 x 7 x 7", sympy="[22/7*7*7, 22/7*7*7]", kind="arithmetic", image_id="w1"),
        Line(index=3, written="= 22 x 14 = 308", sympy="[22*14, 308]", kind="arithmetic", image_id="w1"),
    ]
    state = _state(lines, location_line=3)
    correct_fix = _assess("[22*7, 154]", kind="arithmetic")
    assert verify_fix(state, correct_fix) is True
    still_wrong = _assess("[22*7, 308]", kind="arithmetic")  # internally inconsistent: 22*7 != 308
    assert verify_fix(state, still_wrong) is False


def test_verify_fix_arithmetic_line_checked_even_with_no_reference_line():
    # the arithmetic check must run BEFORE the reference-line lookup, so an
    # arithmetic fix on line 1 (no question sympy, no earlier line) still
    # verifies instead of falling through to None.
    lines = [Line(index=1, written="= 22 x 14 = 308", sympy="[22*14, 308]", kind="arithmetic", image_id="w1")]
    state = _state(lines, location_line=1)  # no question_sympy either
    correct_fix = _assess("[22*7, 154]", kind="arithmetic")
    assert verify_fix(state, correct_fix) is True
    still_wrong = _assess("[22*7, 308]", kind="arithmetic")
    assert verify_fix(state, still_wrong) is False


# --- verify_final ------------------------------------------------------------

def test_verify_final_solved_form_matches_reference():
    reference = Reference(final_sympy="[Eq(x, S(1)/2), Eq(x, 3)]", final_kind="equation")
    state = _state([], location_line=None, reference=reference)
    correct = _assess("[Eq(x, 1/2), Eq(x, 3)]")
    assert verify_final(state, correct) is True
    wrong = _assess("[Eq(x, 1), Eq(x, 3)]")
    assert verify_final(state, wrong) is False


def test_verify_final_not_solved_form_is_none():
    reference = Reference(final_sympy="[Eq(x, S(1)/2), Eq(x, 3)]", final_kind="equation")
    state = _state([], location_line=None, reference=reference)
    midstep = _assess("Eq(2*x - 1, 0)")  # a working step, not a final solved form
    assert verify_final(state, midstep) is None


def test_verify_final_arithmetic_numeric_compare():
    reference = Reference(final_sympy="154", final_kind="arithmetic")
    state = _state([], location_line=None, reference=reference)
    assert verify_final(state, _assess("154", kind="arithmetic")) is True
    assert verify_final(state, _assess("308", kind="arithmetic")) is False


def test_verify_final_no_reference_final_sympy_is_none():
    reference = Reference(final_sympy=None, final_kind="reasoning")
    state = _state([], location_line=None, reference=reference)
    assert verify_final(state, _assess("Eq(x, 1)")) is None


# --- numeric questions (the real Q4: evaluate 2 sin 30 + 3 tan 45 - cos 60) ----

def _q4_state():
    from app.models import Reference
    lines = [
        Line(index=1, written="2sin30 + 3tan45 - cos60", sympy="2*sin(pi/6) + 3*tan(pi/4) - cos(pi/3)",
             kind="expression", image_id="w1"),
        Line(index=2, written="2(√3/2) + 3(1) - 1/2", sympy="2*(sqrt(3)/2) + 3*1 - 1/2",
             kind="expression", image_id="w1"),
    ]
    reference = Reference(final_answer="7/2", final_sympy="7/2", final_kind="arithmetic")
    return _state(lines, location_line=2, question_sympy="2*sin(pi/6) + 3*tan(pi/4) - cos(pi/3)",
                  question_kind="expression", reference=reference)


def test_numeric_fix_is_verified_even_though_it_evaluates_like_the_line_before():
    state = _q4_state()
    assert verify_fix(state, _assess("2*(1/2) + 3*1 - 1/2", "expression")) is True
    assert verify_fix(state, _assess("2*(1/2) + 3*1 - 1/2", "arithmetic")) is True
    assert verify_fix(state, _assess("2*(sqrt(3)/2) + 3*1 - 1/2", "expression")) is False


def test_numeric_final_needs_the_simplified_value():
    from app.tutor.verification import verify_progress
    state = _q4_state()
    state.last_good_sympy, state.last_good_kind = "2*(1/2) + 3*1 - 1/2", "expression"
    assert verify_progress(state, _assess("[1 + 3 - 1/2, 7/2]", "arithmetic")) == "final"
    assert verify_progress(state, _assess("7/2", "arithmetic")) == "final"
    assert verify_progress(state, _assess("1 + 3 - 1/2", "expression")) == "valid_step"
    assert verify_progress(state, _assess("[1 + 3 - 1/2, 9/2]", "arithmetic")) == "wrong"
    assert verify_progress(state, _assess("1 + 3 + 1/2", "expression")) == "wrong"


def test_numbers_only_equation_from_the_assessor_is_read_as_a_chain():
    from app.tutor.verification import verify_progress
    state = _q4_state()
    state.last_good_sympy, state.last_good_kind = "2*(1/2) + 3*1 - 1/2", "expression"
    assert verify_progress(state, _assess("Eq(1 + 3 - 1/2, 7/2)", "arithmetic")) == "final"
    assert verify_progress(state, _assess("Eq(1 + 3 - 1/2, 9/2)", "arithmetic")) == "wrong"


def test_a_guessed_final_value_is_not_a_fix_of_the_line():
    state = _q4_state()
    assert verify_fix(state, _assess("7/2", "arithmetic")) is None
    assert verify_fix(state, _assess("3.5", "expression")) is None


def test_plain_equals_form_from_the_assessor_is_understood():
    from app.tutor.verification import verify_progress
    state = _q4_state()
    state.last_good_sympy, state.last_good_kind = "2*(1/2) + 3*1 - 1/2", "expression"
    assert verify_progress(state, _assess("1 + 3 - 1/2 = 7/2", "arithmetic")) == "final"
    assert verify_progress(state, _assess("1 + 3 - 1/2 = 9/2", "arithmetic")) == "wrong"


# --- several statements in one message (the real Q2 browser test) ---------

def _q2_finish_state():
    from app.models import Reference
    lines = [
        Line(index=1, written="2x^2 = 6x", sympy="Eq(2*x**2, 6*x)", kind="equation", image_id="w1"),
        Line(index=2, written="2x = 6", sympy="Eq(2*x, 6)", kind="equation", image_id="w1"),
        Line(index=3, written="x = 3", sympy="Eq(x, 3)", kind="equation", image_id="w1"),
    ]
    reference = Reference(final_answer="x = 0, x = 3", final_sympy="[Eq(x, 0), Eq(x, 3)]", final_kind="equation")
    state = _state(lines, location_line=2, question_sympy="Eq(2*x**2, 6*x)", question_kind="equation",
                   reference=reference)
    state.last_good_sympy, state.last_good_kind = "Eq(2*x**2 - 6*x, 0)", "equation"
    return state


def test_working_then_answer_in_one_message_counts_as_final():
    from app.tutor.verification import verify_progress
    state = _q2_finish_state()
    both = _assess("Eq(2*x*(x - 3), 0), [Eq(x, 0), Eq(x, 3)]")
    assert verify_progress(state, both) == "final"


def test_a_wrong_step_before_a_right_answer_is_not_final():
    from app.tutor.verification import verify_progress
    state = _q2_finish_state()
    hidden_slip = _assess("Eq(2*x*(x + 3), 0), [Eq(x, 0), Eq(x, 3)]")
    assert verify_progress(state, hidden_slip) != "final"


def test_fix_followed_by_more_working_still_verifies_the_fix():
    state = _q2_finish_state()
    fix_and_more = _assess("Eq(2*x**2 - 6*x, 0), Eq(2*x*(x - 3), 0)")
    assert verify_fix(state, fix_and_more) is True


def test_comma_separated_roots_are_one_answer():
    from app.tutor.verification import verify_progress
    state = _q2_finish_state()
    for form in ["Eq(x, 0), Eq(x, 3)", "x=0, x=3", "[Eq(x, 0), Eq(x, 3)]"]:
        assert verify_progress(state, _assess(form)) == "final", form
    assert verify_progress(state, _assess("Eq(x, 0), Eq(x, 2)")) == "wrong"


# --- word problem (heights and distances): first line wrong, question in words --

def _tower_state():
    from app.models import Diagnosis, Reference
    lines = [
        Line(index=1, written="tan 30° = 30/h", sympy="Eq(tan(pi/6), 30/h)", kind="equation", image_id="w1"),
        Line(index=2, written="1/√3 = 30/h", sympy="Eq(1/sqrt(3), 30/h)", kind="equation", image_id="w1"),
        Line(index=3, written="h = 30√3 m", sympy="Eq(h, 30*sqrt(3))", kind="equation", image_id="w1"),
    ]
    reference = Reference(final_answer="10√3 m", final_sympy="10*sqrt(3)", final_kind="arithmetic")
    state = _state(lines, location_line=1, question_sympy=None, question_kind="reasoning", reference=reference)
    state.diagnosis = Diagnosis(first_error_line=1, corrected_step="tan 30° = h/30",
                                corrected_step_sympy="Eq(tan(pi/6), h/30)")
    return state


def test_word_problem_fix_is_checked_against_the_corrected_step():
    state = _tower_state()
    assert verify_fix(state, _assess("Eq(tan(pi/6), h/30)")) is True
    assert verify_fix(state, _assess("Eq(1/sqrt(3), h/30)")) is True     # an equivalent rewrite
    assert verify_fix(state, _assess("Eq(tan(pi/6), 30/h)")) is False    # still inverted


def test_numeric_final_given_as_variable_equals_value():
    from app.tutor.verification import verify_progress
    state = _tower_state()
    state.last_good_sympy, state.last_good_kind = "Eq(tan(pi/6), h/30)", "equation"
    assert verify_progress(state, _assess("Eq(h, 10*sqrt(3))")) == "final"
    assert verify_progress(state, _assess("Eq(h, 30*sqrt(3))")) != "final"

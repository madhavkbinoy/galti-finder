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

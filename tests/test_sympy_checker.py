from app.verify.sympy_checker import check_arithmetic, check_lines, is_solved_form, parse


def test_sign_slip_when_taking_common_factor():
    question = ("Eq(2*x**2 - 7*x + 3, 0)", "equation")
    lines = [
        ("Eq(2*x**2 - 6*x - x + 3, 0)", "equation"),
        ("Eq(2*x*(x - 3) + 1*(x - 3), 0)", "equation"),
        ("Eq((2*x + 1)*(x - 3), 0)", "equation"),
        ("[Eq(x, -1/2), Eq(x, 3)]", "equation"),
    ]
    assert check_lines(question, lines) == [True, False, None, None]


def test_correct_quadratic_with_or_alternatives():
    question = ("Eq(x**2 - 5*x + 6, 0)", "equation")
    lines = [
        ("Eq((x - 2)*(x - 3), 0)", "equation"),
        ("[Eq(x - 2, 0), Eq(x - 3, 0)]", "equation"),
        ("[Eq(x, 2), Eq(x, 3)]", "equation"),
    ]
    assert check_lines(question, lines) == [True, True, True]


def test_moving_term_without_flipping_sign():
    assert check_lines(("Eq(2*x + 5, 11)", "equation"), [("Eq(2*x, 11 + 5)", "equation")]) == [False]


def test_lost_negative_root():
    assert check_lines(("Eq(x**2, 9)", "equation"), [("Eq(x, 3)", "equation")]) == [False]
    assert check_lines(("Eq(x**2, 9)", "equation"), [("[Eq(x, 3), Eq(x, -3)]", "equation")]) == [True]


def test_dividing_by_variable_loses_root():
    assert check_lines(("Eq(x*(x - 3), 0)", "equation"), [("Eq(x - 3, 0)", "equation")]) == [False]


def test_square_of_sum_misconception_in_identity():
    lines = [
        ("(sin(A) + cos(A))**2", "expression"),
        ("sin(A)**2 + cos(A)**2", "expression"),
    ]
    assert check_lines((None, "reasoning"), lines) == [None, False]


def test_correct_identity_steps():
    lines = [
        ("(sin(A) + cos(A))**2", "expression"),
        ("sin(A)**2 + 2*sin(A)*cos(A) + cos(A)**2", "expression"),
        ("1 + 2*sin(A)*cos(A)", "expression"),
    ]
    assert check_lines((None, "reasoning"), lines) == [None, True, True]


def test_simultaneous_equations_elimination():
    question = ("[Eq(2*x + y, 5), Eq(x - y, 1)]", "system")
    good = [("Eq(3*x, 6)", "equation"), ("Eq(x, 2)", "equation"), ("[Eq(x, 2), Eq(y, 1)]", "system")]
    assert check_lines(question, good) == [True, True, True]
    bad = [("Eq(3*x, 4)", "equation")]  # added 5 and 1 wrongly
    assert check_lines(question, bad) == [False]


def test_multivariable_rearrangement_is_accepted():
    assert check_lines(("Eq(2*x + 3*y, 7)", "equation"), [("Eq(3*y, 7 - 2*x)", "equation")]) == [True]


def test_arithmetic_lines_checked_on_their_own():
    assert check_arithmetic(parse("[22/7*7*7, 154]")) is True
    assert check_arithmetic(parse("[22/7*7*7, 144]")) is False
    assert check_arithmetic(parse("[3.14*7*7, 153.86]")) is True
    assert check_arithmetic(parse("[3.14*7*7, 154]")) is True   # rounding tolerated


def test_reasoning_lines_are_skipped_not_flagged():
    question = ("Eq(3*x, 12)", "equation")
    lines = [(None, "reasoning"), ("Eq(x, 4)", "equation")]
    assert check_lines(question, lines) == [None, True]


def test_unparseable_text_is_unknown():
    assert check_lines(("Eq(3*x, 12)", "equation"), [("Let x be the number", "equation")]) == [None]


def test_solved_form():
    assert is_solved_form(parse("[Eq(x, 2), Eq(x, 3)]"))
    assert not is_solved_form(parse("Eq(x - 2, 0)"))


def test_or_form_alternatives_match_list_form():
    assert check_lines(("Eq(2*x**2, 6*x)", "equation"), [("Or(Eq(x, 0), Eq(x, 3))", "equation")]) == [True]
    assert is_solved_form(parse("Or(Eq(x, 0), Eq(x, 3))"))


def test_parse_chain_equals_forms():
    from app.verify.sympy_checker import parse_chain
    assert parse_chain("1 + 3 - 1/2 = 7/2") == [parse("1 + 3 - 1/2"), parse("7/2")]
    assert is_solved_form(parse_chain("x = 3"))

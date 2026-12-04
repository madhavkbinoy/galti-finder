from app.models import Assessment, ErrorLocation
from app.tutor.ladder import MAX_LEVEL
from app.tutor.state_machine import next_turn, spot_guess, start


def _assess(label, sympy="x", kind="equation") -> Assessment:
    return Assessment(label=label, student_math_sympy=sympy, student_math_kind=kind)


# --- start ---------------------------------------------------------------

def test_start_no_error():
    phase, level, directive = start(ErrorLocation(mode="no_error"))
    assert phase == "explain" and level == 0
    assert directive.situation == "no_error" and directive.phase == "explain"
    assert directive.allow_corrected_step is False


def test_start_ask_to_explain():
    phase, level, directive = start(ErrorLocation(mode="ask_to_explain"))
    assert phase == "fix_line" and level == 0 and directive.situation == "ask_to_explain"


def test_start_tutor():
    phase, level, directive = start(ErrorLocation(mode="tutor"))
    assert phase == "fix_line" and level == 0 and directive.situation == "opening"


# --- Phase 5b: "find it yourself first" (spot stage) -------------------------

def test_start_spot_first_enters_the_spot_stage():
    phase, level, directive = start(ErrorLocation(mode="tutor"), spot_first=True)
    assert phase == "spot" and level == 0 and directive.situation == "spot_prompt"


def test_start_without_spot_first_is_unchanged():
    phase, level, directive = start(ErrorLocation(mode="tutor"), spot_first=False)
    assert phase == "fix_line" and directive.situation == "opening"


def test_start_ask_to_explain_skips_the_spot_stage_even_when_enabled():
    phase, level, directive = start(ErrorLocation(mode="ask_to_explain"), spot_first=True)
    assert phase == "fix_line" and directive.situation == "ask_to_explain"


def test_start_no_error_skips_the_spot_stage_even_when_enabled():
    phase, level, directive = start(ErrorLocation(mode="no_error"), spot_first=True)
    assert phase == "explain" and directive.situation == "no_error"


def test_spot_guess_found():
    result, phase, attempts = spot_guess(2, 2, 0)
    assert result == "found" and phase == "fix_line" and attempts == 0


def test_spot_guess_not_sure_reveals():
    result, phase, attempts = spot_guess(2, None, 0)
    assert result == "revealed" and phase == "fix_line" and attempts == 0


def test_spot_guess_first_wrong_guess_tries_again():
    result, phase, attempts = spot_guess(2, 1, 0)
    assert result == "try_again" and phase == "spot" and attempts == 1


def test_spot_guess_second_wrong_guess_reveals():
    result, phase, attempts = spot_guess(2, 3, 1)
    assert result == "revealed" and phase == "fix_line" and attempts == 2


# --- fix_line --------------------------------------------------------------

def test_fix_line_correct_moves_to_finish_and_resets_level():
    phase, level, stuck, d = next_turn("fix_line", 1, 0, _assess("correct"), None)
    assert phase == "finish" and level == 0 and stuck == 0 and d.situation == "fixed"
    assert d.allow_corrected_step is True  # finish always knows the corrected step


def test_fix_line_incorrect_climbs_and_counts_stuck():
    phase, level, stuck, d = next_turn("fix_line", 1, 0, _assess("incorrect"), None)
    assert phase == "fix_line" and level == 2 and stuck == 1 and d.situation == "still_wrong"


def test_fix_line_confused_climbs_and_counts_stuck():
    phase, level, stuck, d = next_turn("fix_line", 0, 2, _assess("confused"), None)
    assert phase == "fix_line" and level == 1 and stuck == 3 and d.situation == "confused"


def test_fix_line_question_holds_level():
    phase, level, stuck, d = next_turn("fix_line", 2, 1, _assess("question"), None)
    assert phase == "fix_line" and level == 2 and stuck == 1 and d.situation == "answer_question"


def test_fix_line_off_topic_holds_level():
    phase, level, stuck, d = next_turn("fix_line", 2, 1, _assess("off_topic"), None)
    assert phase == "fix_line" and level == 2 and stuck == 1 and d.situation == "redirect"


def test_fix_line_wants_answer_climbs_without_stuck():
    phase, level, stuck, d = next_turn("fix_line", 1, 0, _assess("wants_answer"), None)
    assert phase == "fix_line" and level == 2 and stuck == 0 and d.situation == "wants_answer"


def test_fix_line_level_caps_at_max():
    phase, level, stuck, d = next_turn("fix_line", MAX_LEVEL, 3, _assess("incorrect"), None)
    assert level == MAX_LEVEL
    assert d.allow_corrected_step is True  # level == MAX_LEVEL in fix_line


def test_fix_line_below_max_does_not_allow_corrected_step():
    _, level, _, d = next_turn("fix_line", 1, 0, _assess("incorrect"), None)
    assert level < MAX_LEVEL
    assert d.allow_corrected_step is False


# --- finish ------------------------------------------------------------------

def test_finish_correct_moves_to_done():
    phase, level, stuck, d = next_turn("finish", 2, 1, _assess("correct"), None)
    assert phase == "done" and d.situation == "solved" and d.allow_corrected_step is True


def test_finish_incorrect_climbs_the_finish_ladder():
    phase, level, stuck, d = next_turn("finish", 2, 1, _assess("incorrect"), None)
    assert phase == "finish" and level == 3 and stuck == 2 and d.situation == "finish_wrong"


def test_finish_confused_climbs_the_finish_ladder():
    phase, level, stuck, d = next_turn("finish", 2, 1, _assess("confused"), None)
    assert phase == "finish" and level == 3 and stuck == 2 and d.situation == "confused"


# --- Phase 5a: stricter progress -------------------------------------------

def test_yes_to_a_hint_is_progress_not_a_fix():
    phase, level, _, d = next_turn("fix_line", 2, 1, _assess("progress"), None, fix_checkable=True)
    assert phase == "fix_line" and level == 2 and d.situation == "progress"


def test_unverified_correct_on_checkable_line_is_only_progress():
    phase, _, _, d = next_turn("fix_line", 1, 0, _assess("correct"), None, fix_checkable=True)
    assert phase == "fix_line" and d.situation == "progress"


def test_unverified_correct_on_uncheckable_line_still_advances():
    phase, _, _, d = next_turn("fix_line", 1, 0, _assess("correct"), None, fix_checkable=False)
    assert phase == "finish" and d.situation == "fixed"


def test_wrong_maths_in_a_question_stays_a_question():
    phase, level, _, d = next_turn("fix_line", 1, 0, _assess("question"), False, fix_checkable=True)
    assert phase == "fix_line" and level == 1 and d.situation == "answer_question"


def test_finish_valid_step_is_progress_not_done():
    phase, level, _, d = next_turn("finish", 0, 0, _assess("correct"), True,
                                   final_checkable=True, progress="valid_step")
    assert phase == "finish" and level == 0 and d.situation == "progress"


def test_finish_verified_final_answer_is_done():
    phase, _, _, d = next_turn("finish", 1, 0, _assess("correct"), True,
                               final_checkable=True, progress="final")
    assert phase == "done" and d.situation == "solved"


def test_finish_wrong_step_climbs():
    phase, level, _, d = next_turn("finish", 0, 0, _assess("correct"), False,
                                   final_checkable=True, progress="wrong")
    assert phase == "finish" and level == 1 and d.situation == "finish_wrong"


def test_finish_unverified_correct_is_only_progress_when_checkable():
    phase, _, _, d = next_turn("finish", 0, 0, _assess("correct"), None, final_checkable=True)
    assert phase == "finish" and d.situation == "progress"
    phase, _, _, d = next_turn("finish", 0, 0, _assess("correct"), None, final_checkable=False)
    assert phase == "done" and d.situation == "solved"


def test_finish_question():
    phase, level, stuck, d = next_turn("finish", 2, 0, _assess("question"), None)
    assert phase == "finish" and stuck == 0 and d.situation == "answer_question"


def test_finish_off_topic():
    phase, level, stuck, d = next_turn("finish", 2, 0, _assess("off_topic"), None)
    assert phase == "finish" and d.situation == "redirect"


def test_finish_wants_answer():
    phase, level, stuck, d = next_turn("finish", 2, 0, _assess("wants_answer"), None)
    assert phase == "finish" and d.situation == "wants_answer"


# --- explain / done ----------------------------------------------------------

def test_explain_any_label_moves_to_done():
    phase, level, stuck, d = next_turn("explain", 0, 0, _assess("correct"), None)
    assert phase == "done" and d.situation == "explained"

    phase, level, stuck, d = next_turn("explain", 0, 0, _assess("confused"), None)
    assert phase == "done" and d.situation == "explained"


def test_done_phase_is_idle():
    phase, level, stuck, d = next_turn("done", 3, 2, _assess("correct"), None)
    assert phase == "done" and level == 3 and stuck == 2


# --- verified overrides the label -------------------------------------------

def test_verified_true_overrides_incorrect_label_to_correct():
    # the assessor mislabels the student's correct fix as "incorrect"; SymPy wins
    phase, level, stuck, d = next_turn("fix_line", 1, 0, _assess("incorrect"), True)
    assert phase == "finish" and d.situation == "fixed"


def test_verified_false_overrides_correct_label_to_incorrect():
    phase, level, stuck, d = next_turn("fix_line", 1, 0, _assess("correct"), False)
    assert phase == "fix_line" and level == 2 and d.situation == "still_wrong"


def test_verified_false_does_not_touch_non_correctness_labels():
    # verified is only meaningful for correct/incorrect; a genuine question stays a question
    phase, level, stuck, d = next_turn("fix_line", 1, 0, _assess("question"), False)
    assert phase == "fix_line" and level == 1 and d.situation == "answer_question"


def test_verified_none_leaves_the_ai_label_alone():
    phase, level, stuck, d = next_turn("fix_line", 1, 0, _assess("correct"), None)
    assert phase == "finish" and d.situation == "fixed"


def test_correct_work_situations_forbid_hinting_at_a_mistake():
    from app.tutor.state_machine import SITUATIONS
    for key in ("no_error", "explained"):
        assert "there is none" in SITUATIONS[key]

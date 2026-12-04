"""Decides what the tutor should do next: pure code, no AI. See BUILD_PLAN 3.3
and Phase 5a ("Guided finishing + stricter progress").

A SymPy verdict on the student's own maths always overrides the AI's label
(assessor.py can misjudge a correct answer as wrong or vice versa; SymPy can't).

Phase 5a fix: a "correct" label is no longer enough on its own to advance the
phase whenever SymPy *could* have checked the claim but didn't get a parsed
line to check (e.g. the student just said "yes" to a worked-example question).
That case is downgraded to "progress" - real engagement, not yet the goal -
so fix_line only promotes to finish once SymPy actually verifies a rewrite
(or the error line was never checkable in the first place), and finish only
ends the session once SymPy actually verifies the final answer (or the final
answer was never checkable).
"""

from typing import Optional, Tuple

from ..models import Assessment, Directive, ErrorLocation, Phase
from .ladder import MAX_LEVEL

SITUATIONS = {
    "opening": "Start by naming what they did right (correct_so_far), then apply the current level.",
    "ask_to_explain": "Praise briefly, then ask them to explain how they got from line {n-1} to line {n}. "
                      "Do not claim there is an error.",
    "no_error": "Their work is completely correct. Praise specifically, then ask them to explain the key step "
                "in their own words. Do not hint at, or ask them to re-check, any mistake: there is none.",
    "still_wrong": "Say so kindly without discouraging, then apply the (now higher) level.",
    "confused": "Reassure, use simpler words, apply the (now higher) level.",
    "progress": "They're engaging well but haven't reached the goal yet. Affirm briefly and specifically, "
               "then nudge them towards the goal with the current level (fix_line: ask them to now rewrite "
               "line {n} correctly; finish: ask what the next step is).",
    "answer_question": "Answer it briefly (without giving the answer or the corrected line unless allowed), "
                       "then return to line {n}.",
    "redirect": "Gently bring them back to line {n}.",
    "wants_answer": "Kindly refuse to give the final answer; explain they're close; apply the current level.",
    "fixed": "Confirm briefly and specifically, then ask them to finish the problem from their corrected "
            "line on their own.",
    "finish_wrong": "Encourage them to recheck their steps after the corrected line. Do not reveal the answer.",
    "solved": "Celebrate briefly, then state the takeaway as \"Remember: ...\". No question.",
    "explained": "Their work is completely correct. Thank them and confirm their understanding of their method. "
                 "Do not suggest re-checking anything or hint at any mistake: there is none. No question.",
    "spotted": "They found the broken line themselves. Praise that specifically (finding your own mistake is "
              "a real skill), then apply the current level without saying what the mistake is.",
}


def _directive(phase: Phase, level: int, situation: str) -> Directive:
    allow = phase in ("finish", "done") or (phase == "fix_line" and level == MAX_LEVEL)
    return Directive(level=level, phase=phase, situation=situation, allow_corrected_step=allow)


def start(location: ErrorLocation, spot_first: bool = False) -> Tuple[Phase, int, Directive]:
    """`spot_first` only matters for the ordinary tutor case: the student is
    asked to find the broken line themselves before it is shown (Phase 5b).
    Skipped when SymPy and the AI disagree (ask_to_explain) or the work is
    correct (no_error) - there is nothing to hunt for in either case."""
    if location.mode == "no_error":
        phase, situation = "explain", "no_error"
    elif location.mode == "ask_to_explain":
        phase, situation = "fix_line", "ask_to_explain"
    elif spot_first:
        phase, situation = "spot", "spot_prompt"
    else:
        phase, situation = "fix_line", "opening"
    level = 0
    return phase, level, _directive(phase, level, situation)


def spot_guess(error_line: int, guess: Optional[int], attempts: int) -> Tuple[str, Phase, int]:
    """The student's guess at which line is broken, before it is revealed.
    Returns (result, new_phase, new_attempts): "found" on the right line,
    "revealed" when they say they're not sure or have already missed once,
    "try_again" on a first wrong guess (templated message, stays in "spot")."""
    if guess == error_line:
        return "found", "fix_line", attempts
    if guess is None:
        return "revealed", "fix_line", attempts
    if attempts == 0:
        return "try_again", "spot", 1
    return "revealed", "fix_line", attempts + 1


def _effective_fix_label(assessment: Assessment, verified: Optional[bool], fix_checkable: bool) -> str:
    """verified (from verify_fix) always wins when SymPy has a verdict. When it
    doesn't (verified is None), a "correct" label is trusted only if the error
    line was never checkable in the first place; otherwise it is downgraded to
    "progress" - SymPy hasn't actually seen a rewrite to confirm."""
    if verified is True:
        return "correct"
    if verified is False and assessment.label in ("correct", "progress", "incorrect"):
        return "incorrect"
    if assessment.label == "correct" and fix_checkable:
        return "progress"
    return assessment.label


def _effective_finish_label(assessment: Assessment, progress: Optional[str], final_checkable: bool) -> str:
    """progress (from verify_progress) always wins when SymPy has a verdict.
    Mirrors _effective_fix_label's "correct" downgrade when SymPy had nothing
    to check."""
    if progress == "final":
        return "correct"
    if progress == "valid_step":
        return "progress"
    if progress == "wrong":
        return "incorrect"
    if assessment.label == "correct" and final_checkable:
        return "progress"
    return assessment.label


def next_turn(phase: Phase, level: int, stuck_count: int, assessment: Assessment,
             verified: Optional[bool], fix_checkable: bool = False, final_checkable: bool = False,
             progress: Optional[str] = None) -> Tuple[Phase, int, int, Directive]:
    if phase == "done":
        return phase, level, stuck_count, _directive(phase, level, "solved")

    if phase == "explain":
        new_phase = "done"
        return new_phase, level, stuck_count, _directive(new_phase, level, "explained")

    if phase == "fix_line":
        label = _effective_fix_label(assessment, verified, fix_checkable)
        if label == "correct":
            new_phase, new_level = "finish", 0  # reset the hint level on entering finish
            return new_phase, new_level, stuck_count, _directive(new_phase, new_level, "fixed")
        if label == "progress":
            return phase, level, stuck_count, _directive(phase, level, "progress")
        if label == "incorrect":
            new_level = min(level + 1, MAX_LEVEL)
            return phase, new_level, stuck_count + 1, _directive(phase, new_level, "still_wrong")
        if label == "confused":
            new_level = min(level + 1, MAX_LEVEL)
            return phase, new_level, stuck_count + 1, _directive(phase, new_level, "confused")
        if label == "question":
            return phase, level, stuck_count, _directive(phase, level, "answer_question")
        if label == "off_topic":
            return phase, level, stuck_count, _directive(phase, level, "redirect")
        if label == "wants_answer":
            new_level = min(level + 1, MAX_LEVEL)
            return phase, new_level, stuck_count, _directive(phase, new_level, "wants_answer")

    if phase == "finish":
        label = _effective_finish_label(assessment, progress, final_checkable)
        if label == "correct":
            new_phase = "done"
            return new_phase, level, stuck_count, _directive(new_phase, level, "solved")
        if label == "progress":
            return phase, level, stuck_count, _directive(phase, level, "progress")
        if label == "incorrect":
            new_level = min(level + 1, MAX_LEVEL)
            return phase, new_level, stuck_count + 1, _directive(phase, new_level, "finish_wrong")
        if label == "confused":
            new_level = min(level + 1, MAX_LEVEL)
            return phase, new_level, stuck_count + 1, _directive(phase, new_level, "confused")
        if label == "question":
            return phase, level, stuck_count, _directive(phase, level, "answer_question")
        if label == "off_topic":
            return phase, level, stuck_count, _directive(phase, level, "redirect")
        if label == "wants_answer":
            new_level = min(level + 1, MAX_LEVEL)
            return phase, new_level, stuck_count, _directive(phase, new_level, "wants_answer")

    # Defensive fallback: an unrecognised phase/label combination stays put.
    return phase, level, stuck_count, _directive(phase, level, "redirect")

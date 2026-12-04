"""Decides what the tutor should do next: pure code, no AI. See BUILD_PLAN 3.3.

A SymPy verdict on the student's own maths always overrides the AI's label
(assessor.py can misjudge a correct answer as wrong or vice versa; SymPy can't).
"""

from typing import Tuple

from ..models import Assessment, Directive, ErrorLocation, Phase
from .ladder import MAX_LEVEL

SITUATIONS = {
    "opening": "Start by naming what they did right (correct_so_far), then apply the current level.",
    "ask_to_explain": "Praise briefly, then ask them to explain how they got from line {n-1} to line {n}. "
                      "Do not claim there is an error.",
    "no_error": "Praise specifically, then ask them to explain the key step in their own words.",
    "still_wrong": "Say so kindly without discouraging, then apply the (now higher) level.",
    "confused": "Reassure, use simpler words, apply the (now higher) level.",
    "answer_question": "Answer it briefly (without giving the answer or the corrected line unless allowed), "
                       "then return to line {n}.",
    "redirect": "Gently bring them back to line {n}.",
    "wants_answer": "Kindly refuse to give the final answer; explain they're close; apply the current level.",
    "fixed": "Confirm briefly and specifically, then ask them to finish the problem from their corrected "
            "line on their own.",
    "finish_wrong": "Encourage them to recheck their steps after the corrected line. Do not reveal the answer.",
    "solved": "Celebrate briefly, then state the takeaway as \"Remember: ...\". No question.",
    "explained": "Thank them and confirm their understanding. No question.",
}


def _directive(phase: Phase, level: int, situation: str) -> Directive:
    allow = phase in ("finish", "done") or (phase == "fix_line" and level == MAX_LEVEL)
    return Directive(level=level, phase=phase, situation=situation, allow_corrected_step=allow)


def start(location: ErrorLocation) -> Tuple[Phase, int, Directive]:
    if location.mode == "no_error":
        phase, situation = "explain", "no_error"
    elif location.mode == "ask_to_explain":
        phase, situation = "fix_line", "ask_to_explain"
    else:
        phase, situation = "fix_line", "opening"
    level = 0
    return phase, level, _directive(phase, level, situation)


def _effective_label(assessment: Assessment, verified) -> str:
    if verified is True:
        return "correct"
    if verified is False and assessment.label in ("correct", "incorrect"):
        return "incorrect"
    return assessment.label


def next_turn(phase: Phase, level: int, stuck_count: int, assessment: Assessment,
             verified) -> Tuple[Phase, int, int, Directive]:
    label = _effective_label(assessment, verified)

    if phase == "done":
        return phase, level, stuck_count, _directive(phase, level, "solved")

    if phase == "explain":
        new_phase = "done"
        return new_phase, level, stuck_count, _directive(new_phase, level, "explained")

    if phase == "fix_line":
        if label == "correct":
            new_phase = "finish"
            return new_phase, level, stuck_count, _directive(new_phase, level, "fixed")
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
        if label == "correct":
            new_phase = "done"
            return new_phase, level, stuck_count, _directive(new_phase, level, "solved")
        if label in ("incorrect", "confused"):
            return phase, level, stuck_count + 1, _directive(phase, level, "finish_wrong")
        if label == "question":
            return phase, level, stuck_count, _directive(phase, level, "answer_question")
        if label == "off_topic":
            return phase, level, stuck_count, _directive(phase, level, "redirect")
        if label == "wants_answer":
            return phase, level, stuck_count, _directive(phase, level, "wants_answer")

    # Defensive fallback: an unrecognised phase/label combination stays put.
    return phase, level, stuck_count, _directive(phase, level, "redirect")

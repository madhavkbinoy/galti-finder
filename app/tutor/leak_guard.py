"""The last line of defence against revealing the answer. Pure code: the
product's one hard rule (never leak the answer) must not depend on the model
getting a prompt instruction right every time.
"""

from typing import Dict, Optional

from ..models import Diagnosis, Language, Phase, Reference

STRIP_CHARS = ("$", " ", "\\", "{", "}")


def normalise(text: str) -> str:
    text = text.lower()
    text = text.replace("−", "-").replace("×", "*").replace("÷", "/")
    for ch in STRIP_CHARS:
        text = text.replace(ch, "")
    return text


def find_leak(message: str, reference: Reference, diagnosis: Optional[Diagnosis],
              allow_corrected_step: bool, phase: Phase, student_text: str = "") -> Optional[str]:
    """`student_text` is everything the student has written themselves so far
    (their transcribed lines plus their chat messages): a form they already
    wrote is not a leak when the tutor quotes it back at them."""
    if phase == "done":
        return None
    normalised = normalise(message)
    student_normalised = normalise(student_text)

    for form in reference.answer_forms:
        norm_form = normalise(form)
        if not norm_form:
            continue
        if len(norm_form) <= 2 and norm_form.isdigit():
            continue  # too many false hits, e.g. "line 3"
        if norm_form in student_normalised:
            continue  # they already wrote this themselves
        if norm_form in normalised:
            return form

    if not allow_corrected_step and diagnosis and diagnosis.corrected_step:
        norm_corrected = normalise(diagnosis.corrected_step)
        if (len(norm_corrected) >= 5 and norm_corrected in normalised
                and norm_corrected not in student_normalised):
            return diagnosis.corrected_step

    return None


# Used when the model keeps leaking: a safe nudge that still matches the hint
# level, so a blocked reply doesn't collapse into the same generic line.
LEVEL_FALLBACK_EN = {
    ("fix_line", 0): "Take another careful look at line {n}. What changes between line {n-1} and line {n}?",
    ("fix_line", 1): "Think about the rule you used to get from line {n-1} to line {n}. Does it work for every "
                     "possible value, or could it lose something?",
    ("fix_line", 2): "Try the same step on a simpler equation with a different letter first. Does it still keep "
                     "every solution?",
    ("fix_line", 3): "Instead of the step you took on line {n}, try rewriting line {n-1} a different way, keeping "
                     "every term. What do you get?",
    ("fix_line", 4): "Start again from line {n-1} and rewrite it carefully, keeping every term. What do you get?",
    ("finish", 0): "Nice, keep going from your last correct line. What do you think the next step is?",
    ("finish", 1): "Which rule would help you take the next step from your last correct line?",
    ("finish", 2): "Try the same move on a small example with a different letter, then do it on yours. What do you get?",
    ("finish", 3): "Look for something every term has in common, and take it out. What's left?",
    ("finish", 4): "Take it one small step at a time from your last correct line. What comes next?",
}

FALLBACK: Dict[Language, str] = {
    "English": "Take another careful look at line {n}. What changes between line {n-1} and line {n}?",
    "Hindi": "लाइन {n} को एक बार फिर ध्यान से देखो। लाइन {n-1} और लाइन {n} के बीच क्या बदलता है?",
    "Hinglish": "Line {n} ko ek baar phir se dhyaan se dekho. Line {n-1} aur line {n} ke beech kya badalta hai?",
}

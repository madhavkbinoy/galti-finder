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


FALLBACK: Dict[Language, str] = {
    "English": "Take another careful look at line {n}. What changes between line {n-1} and line {n}?",
    "Hindi": "लाइन {n} को एक बार फिर ध्यान से देखो। लाइन {n-1} और लाइन {n} के बीच क्या बदलता है?",
    "Hinglish": "Line {n} ko ek baar phir se dhyaan se dekho. Line {n-1} aur line {n} ke beech kya badalta hai?",
}

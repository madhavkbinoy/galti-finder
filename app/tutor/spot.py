"""Templated messages for the "find it yourself first" spot stage
(BUILD_PLAN "Phase 5b"). Pure code, no AI: hunting for your own mistake is
the strongest "not a regular AI tutor" moment in the demo, and it only works
if it costs nothing to try - so this stage never calls Gemini, and saves a
call whenever the student finds the line themselves.

Styled like leak_guard.FALLBACK: one dict per language, `{k}` substituted
for the line number in the student's guess.
"""

from typing import Dict, Optional

from ..models import Language

SPOT_MESSAGES: Dict[Language, Dict[str, str]] = {
    "English": {
        "prompt": "Before I show you, look at your working. Which line do you think went wrong?",
        "try_again_later": "Line {k} checks out. The mistake comes later. Which line do you think it is?",
        "try_again_earlier": "The mistake is before line {k}. Have another look.",
        "guess": "I think it's line {k}",
        "not_sure": "I'm not sure",
        "reveal_after_miss": "Not quite: it's line {n}. ",
    },
    "Hindi": {
        "prompt": "दिखाने से पहले, अपनी working को ध्यान से देखो। तुम्हें क्या लगता है कौन सी लाइन में गलती है?",
        "try_again_later": "लाइन {k} सही है। गलती आगे किसी लाइन में है। तुम्हें क्या लगता है कौन सी लाइन है?",
        "try_again_earlier": "गलती लाइन {k} से पहले है। एक बार फिर ध्यान से देखो।",
        "guess": "मुझे लगता है लाइन {k} में गलती है",
        "not_sure": "मुझे नहीं पता",
        "reveal_after_miss": "नहीं, गलती लाइन {n} में है। ",
    },
    "Hinglish": {
        "prompt": "Dikhaane se pehle, apni working ko dhyaan se dekho. Tumhe kya lagta hai kaunsi line mein galti hai?",
        "try_again_later": "Line {k} sahi hai. Galti aage kisi line mein hai. Tumhe kya lagta hai kaunsi line hai?",
        "try_again_earlier": "Galti line {k} se pehle hai. Ek baar phir dhyaan se dekho.",
        "guess": "Mujhe lagta hai line {k} mein galti hai",
        "not_sure": "Mujhe nahi pata",
        "reveal_after_miss": "Nahi, galti line {n} mein hai. ",
    },
}


def prompt(language: Language) -> str:
    return SPOT_MESSAGES[language]["prompt"]


def try_again_message(language: Language, guess: int, error_line: int) -> str:
    """`guess` is the student's wrong guess; `error_line` is the real one
    (never revealed - only used to pick "later" vs "before line {k}")."""
    key = "try_again_earlier" if guess > error_line else "try_again_later"
    return SPOT_MESSAGES[language][key].replace("{k}", str(guess))


def guess_text(language: Language, line: Optional[int]) -> str:
    if line is None:
        return SPOT_MESSAGES[language]["not_sure"]
    return SPOT_MESSAGES[language]["guess"].replace("{k}", str(line))


def reveal_after_miss(language: Language, error_line: int) -> str:
    """Prefix for the tutor's first hint when a second wrong guess reveals the line."""
    return SPOT_MESSAGES[language]["reveal_after_miss"].replace("{n}", str(error_line))

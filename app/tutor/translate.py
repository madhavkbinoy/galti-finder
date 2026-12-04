"""Translates the takeaway rule into the student's language once a problem is
solved. A separate small call, because the tutor's reply model kept copying
the stored English rule verbatim into Hindi and Hinglish replies.
"""

from typing import Optional

from ..llm.client import LLMError, generate_json
from ..models import Language
from .responder import LANGUAGE_INSTRUCTIONS


def translate_takeaway(text: str, language: Language) -> Optional[str]:
    if language == "English" or not text:
        return None
    try:
        data = generate_json("translate", {"language": LANGUAGE_INSTRUCTIONS[language], "text": text}, light=True)
    except LLMError:
        return None  # the session still finishes; the done card falls back to the tutor's message
    translated = str(data.get("text") or "").strip()
    return translated or None

"""The only module that talks to Gemini. Every call returns parsed JSON.

Prompts live in llm/prompts/<task>.txt and use $placeholders (string.Template),
so the JSON examples inside them don't clash with Python's {} formatting.
"""

import json
import time
from pathlib import Path
from string import Template
from typing import Dict, List, Optional

from google import genai
from google.genai import errors, types

from ..config import settings
from ..models import TaggedImage

PROMPTS_DIR = Path(__file__).parent / "prompts"
RETRYABLE_CODES = {429, 500, 503}

_client = None


class LLMError(RuntimeError):
    pass


def _get_client():
    global _client
    if _client is None:
        if not settings.gemini_api_key:
            raise LLMError("GEMINI_API_KEY is not set. Copy .env.example to .env and add your key.")
        _client = genai.Client(api_key=settings.gemini_api_key)
    return _client


def render_prompt(task: str, variables: Dict[str, str]) -> str:
    template = Template((PROMPTS_DIR / f"{task}.txt").read_text())
    return template.substitute(variables)


def _image_label(image: TaggedImage) -> str:
    if image.role == "question":
        return f"Image {image.id}: QUESTION"
    return f"Image {image.id}: WORKING page {image.page}"


def _parse_json(text: str) -> dict:
    text = text.strip()
    if text.startswith("```"):  # the model occasionally wraps JSON in a fence
        text = text.split("\n", 1)[1].rsplit("```", 1)[0]
    return json.loads(text)


def generate_json(task: str, variables: Dict[str, str], images: Optional[List[TaggedImage]] = None,
                  light: bool = False) -> dict:
    contents = []
    for image in images or []:
        contents.append(_image_label(image))
        contents.append(types.Part.from_bytes(data=image.jpeg, mime_type="image/jpeg"))
    contents.append(render_prompt(task, variables))
    config = types.GenerateContentConfig(response_mime_type="application/json", temperature=0.2)
    model = settings.light_model if light else settings.model

    last_error = None
    for attempt in range(settings.llm_retries):
        try:
            response = _get_client().models.generate_content(model=model, contents=contents, config=config)
            return _parse_json(response.text or "")
        except errors.APIError as exc:
            if exc.code not in RETRYABLE_CODES:
                raise LLMError(f"Gemini error {exc.code}: {exc.message}") from exc
            last_error = exc
        except json.JSONDecodeError as exc:
            last_error = exc
        time.sleep(2 ** (attempt + 1))
    raise LLMError(f"Gemini failed after {settings.llm_retries} attempts: {last_error}")

"""The only module that talks to Gemini. Every call returns parsed JSON.

Prompts live in llm/prompts/<task>.txt and use $placeholders (string.Template),
so the JSON examples inside them don't clash with Python's {} formatting.

The free tier gives each model its own small daily quota, so a call walks a
chain of models (app.config.settings.chain_for) instead of calling a single
one: a model that is out of quota, overloaded or retired is skipped (for a
while, or forever) and the next model in the chain is tried.
"""

import hashlib
import json
import logging
import os
import re
import threading
import time
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import timedelta
from pathlib import Path
from string import Template
from typing import Dict, Iterator, List, Optional, Tuple

import httpx
from google import genai
from google.genai import errors, types

from ..config import settings
from ..models import TaggedImage
from . import usage

PROMPTS_DIR = Path(__file__).parent / "prompts"
CACHE_DIR = Path(__file__).resolve().parent.parent.parent / ".cache" / "llm"

logger = logging.getLogger("galti.llm")

_client = None

# model -> time.monotonic() deadline until which it is skipped; float("inf") = forever.
_unavailable: Dict[str, float] = {}
_unavailable_lock = threading.Lock()

# Set only inside `record_calls()`; lets service.py show the teacher a call log
# without every caller having to thread a logging list through.
_call_log: "ContextVar[Optional[List[dict]]]" = ContextVar("_call_log", default=None)


class LLMError(RuntimeError):
    pass


class _ModelFailure(Exception):
    """Internal: this model should be skipped for this call. `cooldown_until`
    is the new `_unavailable` deadline, or None to not mark it unavailable at all."""

    def __init__(self, reason: str, cooldown_until: Optional[float]):
        super().__init__(reason)
        self.reason = reason
        self.cooldown_until = cooldown_until


def _get_client():
    global _client
    if _client is None:
        if not settings.gemini_api_key:
            raise LLMError("GEMINI_API_KEY is not set. Copy .env.example to .env and add your key.")
        http_options = types.HttpOptions(timeout=settings.call_timeout_s * 1000)
        _client = genai.Client(api_key=settings.gemini_api_key, http_options=http_options)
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


def _cache_enabled() -> bool:
    return os.environ.get("LLM_CACHE") == "1"


def _cache_key(chain: List[str], prompt: str, light: bool, images: Optional[List[TaggedImage]]) -> str:
    """Hashes everything that determines the response, so a stale cache entry
    can never be served for a changed prompt, chain or set of images. Keyed on
    the whole chain (not one model) so a cached answer is reused whichever
    model in the chain actually produced it."""
    digest = hashlib.sha256()
    digest.update(",".join(chain).encode())
    digest.update(prompt.encode())
    digest.update(b"light" if light else b"full")
    for image in images or []:
        digest.update(hashlib.sha256(image.jpeg).digest())
    return digest.hexdigest()


def _cache_path(key: str) -> Path:
    return CACHE_DIR / f"{key}.json"


# -- model availability -------------------------------------------------

def _is_unavailable(model: str) -> bool:
    with _unavailable_lock:
        deadline = _unavailable.get(model)
    return deadline is not None and deadline > time.monotonic()


def _mark_unavailable(model: str, until: float) -> None:
    with _unavailable_lock:
        _unavailable[model] = until


# -- error classification ------------------------------------------------

def _error_detail_entries(exc: errors.APIError) -> List[dict]:
    """google-genai stores the raw error response JSON on `exc.details`, which
    may or may not be wrapped in an {"error": {...}} envelope depending on the
    transport that raised it. Either way, Google's RESOURCE_EXHAUSTED errors
    carry a "details" list with QuotaFailure/RetryInfo entries we need."""
    payload = exc.details if isinstance(exc.details, dict) else {}
    body = payload.get("error", payload) if isinstance(payload, dict) else {}
    entries = body.get("details") if isinstance(body, dict) else None
    return entries if isinstance(entries, list) else []


def _is_daily_quota(exc: errors.APIError) -> bool:
    for entry in _error_detail_entries(exc):
        if not isinstance(entry, dict):
            continue
        for violation in entry.get("violations", []) or []:
            if isinstance(violation, dict) and "PerDay" in str(violation.get("quotaId", "")):
                return True
    return False


def _retry_delay_seconds(exc: errors.APIError, default: float) -> float:
    for entry in _error_detail_entries(exc):
        if isinstance(entry, dict) and "retryDelay" in entry:
            try:
                return float(str(entry["retryDelay"]).rstrip("s"))
            except ValueError:
                pass
    return default


def _quota_limit(exc: errors.APIError) -> Optional[int]:
    """Google puts the numeric daily/minute cap on the QuotaFailure
    violation's `quotaValue`; some error messages also spell it out in
    prose ("... limit: 20 ..."). Returns None if neither is present - the
    ledger then just can't show a known limit for that model yet."""
    for entry in _error_detail_entries(exc):
        if not isinstance(entry, dict):
            continue
        for violation in entry.get("violations", []) or []:
            if isinstance(violation, dict) and violation.get("quotaValue") is not None:
                try:
                    return int(violation["quotaValue"])
                except (TypeError, ValueError):
                    pass
    match = re.search(r"limit[:\s]+(\d+)", exc.message or "", re.IGNORECASE)
    return int(match.group(1)) if match else None


def _classify(exc: errors.APIError) -> Tuple[str, float]:
    """Returns (kind, retry_delay_seconds). kind is one of:
    quota_day, quota_minute, unavailable, not_found, other."""
    code = exc.code
    status = (exc.status or "").upper()
    message = (exc.message or "").lower()
    if code == 429:
        if _is_daily_quota(exc) or "per day" in message:
            return "quota_day", _retry_delay_seconds(exc, default=3600.0)
        return "quota_minute", _retry_delay_seconds(exc, default=5.0)
    if code == 404 or "no longer available" in message:
        return "not_found", 0.0
    if (code and 500 <= code < 600) or status in ("UNAVAILABLE", "DEADLINE_EXCEEDED"):
        return "unavailable", 0.0
    return "other", 0.0


# -- single-model call, with the same-model retries ----------------------

def _call_model(model: str, contents: list, config, task: str) -> dict:
    """Every pass through this loop is one real API attempt, so each is
    logged to the usage ledger on its way out - including the ones that get
    silently retried on the same model (per-minute quota, bad JSON) and
    never reach generate_json's own fallback bookkeeping."""
    retried_quota = False
    retried_json = False
    while True:
        attempt_start = time.monotonic()
        try:
            response = _get_client().models.generate_content(model=model, contents=contents, config=config)
            result = _parse_json(response.text or "")
            usage.record(task, model, "ok", time.monotonic() - attempt_start)
            return result
        except errors.APIError as exc:
            elapsed = time.monotonic() - attempt_start
            kind, delay = _classify(exc)
            if kind == "quota_day":
                retry_until = usage.now_utc() + timedelta(seconds=delay)
                usage.record(task, model, "quota_day", elapsed, limit=_quota_limit(exc), retry_until=retry_until)
                raise _ModelFailure(f"daily quota exhausted (retry in {delay:.0f}s)", time.monotonic() + delay)
            if kind == "quota_minute":
                usage.record(task, model, "quota_minute", elapsed, limit=_quota_limit(exc))
                if retried_quota:
                    raise _ModelFailure("per-minute quota still exceeded", time.monotonic() + 60)
                retried_quota = True
                time.sleep(min(delay, 20))
                continue
            if kind == "unavailable":
                usage.record(task, model, "unavailable", elapsed)
                raise _ModelFailure(f"{exc.code} {exc.status or ''}".strip(), time.monotonic() + 60)
            if kind == "not_found":
                usage.record(task, model, "not_found", elapsed)
                raise _ModelFailure(f"{exc.code} not found", float("inf"))
            usage.record(task, model, "error", elapsed)
            raise LLMError(f"Gemini error {exc.code}: {exc.message}") from exc
        except (httpx.TransportError, TimeoutError):
            # covers connect errors, read errors and timeouts alike.
            usage.record(task, model, "network", time.monotonic() - attempt_start)
            raise _ModelFailure("network error", time.monotonic() + 60)
        except json.JSONDecodeError:
            usage.record(task, model, "bad_json", time.monotonic() - attempt_start)
            if retried_json:
                raise _ModelFailure("invalid JSON twice", None)
            retried_json = True
            continue


# -- call log for the teacher view ---------------------------------------

@contextmanager
def record_calls() -> Iterator[List[dict]]:
    """Inside this context, every generate_json call appends a log entry to
    the returned list. Outside it, nothing is recorded (no-cost by default)."""
    token = _call_log.set([])
    try:
        yield _call_log.get()
    finally:
        _call_log.reset(token)


def _log_call(task: str, model: str, seconds: float, cached: bool, fallbacks: List[str]) -> None:
    log = _call_log.get()
    if log is not None:
        log.append({"task": task, "model": model, "seconds": seconds, "cached": cached, "fallbacks": list(fallbacks)})


# -- public API ------------------------------------------------------------

def generate_json(task: str, variables: Dict[str, str], images: Optional[List[TaggedImage]] = None,
                   light: bool = False) -> dict:
    chain = settings.chain_for(task, light)
    prompt = render_prompt(task, variables)

    cache_path = None
    if _cache_enabled():
        cache_path = _cache_path(_cache_key(chain, prompt, light, images))
        if cache_path.exists():
            _log_call(task, model="cache", seconds=0.0, cached=True, fallbacks=[])
            usage.record_cache_hit(task)
            return json.loads(cache_path.read_text())

    contents = []
    for image in images or []:
        contents.append(_image_label(image))
        contents.append(types.Part.from_bytes(data=image.jpeg, mime_type="image/jpeg"))
    contents.append(prompt)
    config = types.GenerateContentConfig(response_mime_type="application/json", temperature=0.2)

    start = time.monotonic()
    fallbacks: List[str] = []
    reasons: List[str] = []
    for index, model in enumerate(chain):
        if _is_unavailable(model):
            fallbacks.append(model)
            reasons.append(f"{model}: unavailable")
            continue
        # Persistent skip: a daily-quota exhaustion recorded by an earlier
        # process (the server, an eval run, a try_*.py script) wouldn't show
        # up in this process's in-memory `_unavailable` yet, so check the
        # on-disk ledger too before spending a call on a model we already
        # know is dead for the rest of the quota day.
        exhausted = usage.exhausted_until(model)
        if exhausted is not None:
            _mark_unavailable(model, time.monotonic() + max((exhausted - usage.now_utc()).total_seconds(), 0.0))
            fallbacks.append(model)
            reasons.append(f"{model}: daily quota exhausted (from a previous run)")
            continue
        try:
            result = _call_model(model, contents, config, task)
        except _ModelFailure as failure:
            if failure.cooldown_until is not None:
                _mark_unavailable(model, failure.cooldown_until)
            fallbacks.append(model)
            reasons.append(f"{model}: {failure.reason}")
            next_model = chain[index + 1] if index + 1 < len(chain) else "no more models"
            logger.warning("%s: %s %s, trying %s", task, model, failure.reason, next_model)
            continue

        if cache_path is not None:
            cache_path.parent.mkdir(parents=True, exist_ok=True)
            cache_path.write_text(json.dumps(result))
        _log_call(task, model=model, seconds=time.monotonic() - start, cached=False, fallbacks=fallbacks)
        return result

    raise LLMError(f"All models for '{task}' are unavailable right now ({'; '.join(reasons)})")

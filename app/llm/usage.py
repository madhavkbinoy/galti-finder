"""The usage ledger: one append-only JSON-lines file recording every real
Gemini API attempt (never a local/test fake). `client.py` writes to it so the
free tier's daily quota - which resets at midnight Pacific, i.e. mid-afternoon
IST - can be tracked across restarts of the server, eval scripts and
scripts/try_*.py, which all run as separate processes against the same quota.

This module must never raise: a ledger write failure is a nuisance, not a
reason to fail a real tutoring call.
"""

import json
import logging
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Dict, List, Optional
from zoneinfo import ZoneInfo

LEDGER_PATH = Path(__file__).resolve().parent.parent.parent / ".cache" / "usage.jsonl"

PACIFIC = ZoneInfo("America/Los_Angeles")  # where the free tier's daily quota resets
IST = ZoneInfo("Asia/Kolkata")

logger = logging.getLogger("galti.usage")

_write_lock = threading.Lock()

# In-memory cache of the parsed ledger, so `exhausted_until` - which client.py
# checks before every single model attempt - doesn't re-read and re-parse the
# whole file each time. Refreshed at most every 30s, and invalidated
# immediately by our own writes so a model we just marked exhausted is
# skipped straight away.
_CACHE_TTL_S = 30.0
_cache_entries = None  # type: Optional[List[dict]]
_cache_loaded_at = 0.0


def now_utc() -> datetime:
    return datetime.now(timezone.utc)


def quota_day_start(now: Optional[datetime] = None) -> datetime:
    """The most recent midnight in America/Los_Angeles, as an aware datetime
    (the free tier's daily quota resets at this instant)."""
    pacific_now = (now or now_utc()).astimezone(PACIFIC)
    return pacific_now.replace(hour=0, minute=0, second=0, microsecond=0)


def record(task: str, model: str, outcome: str, seconds: float = 0.0,
          limit: Optional[int] = None, retry_until: Optional[datetime] = None) -> None:
    """Appends one line for a real API attempt (or a cache hit). Never raises."""
    entry = {
        "ts": now_utc().isoformat(),
        "task": task,
        "model": model,
        "outcome": outcome,
        "seconds": round(seconds, 3),
        "limit": limit,
        "retry_until": retry_until.isoformat() if retry_until else None,
    }
    try:
        LEDGER_PATH.parent.mkdir(parents=True, exist_ok=True)
        with _write_lock:
            with LEDGER_PATH.open("a") as fh:
                fh.write(json.dumps(entry) + "\n")
    except OSError as exc:
        logger.warning("usage ledger write failed: %s", exc)
    _invalidate_cache()


def record_cache_hit(task: str) -> None:
    record(task, model="cache", outcome="cache")


def _invalidate_cache() -> None:
    global _cache_loaded_at
    _cache_loaded_at = 0.0


def _load_entries() -> List[dict]:
    global _cache_entries, _cache_loaded_at
    now = time.monotonic()
    if _cache_entries is not None and now - _cache_loaded_at < _CACHE_TTL_S:
        return _cache_entries

    entries = []  # type: List[dict]
    try:
        if LEDGER_PATH.exists():
            with LEDGER_PATH.open() as fh:
                for line in fh:
                    line = line.strip()
                    if not line:
                        continue
                    try:
                        entries.append(json.loads(line))
                    except json.JSONDecodeError:
                        continue  # a half-written last line; ignore it
    except OSError as exc:
        logger.warning("usage ledger read failed: %s", exc)

    _cache_entries = entries
    _cache_loaded_at = now
    return entries


def exhausted_until(model: str) -> Optional[datetime]:
    """The latest `retry_until` among `model`'s quota_day entries, if it is
    still in the future - across the whole ledger, not just today, since a
    retry_until recorded yesterday for a ~1hr delay is long past by now but
    one recorded minutes before midnight could still be live. None means the
    model is not known to be exhausted."""
    latest = None
    for entry in _load_entries():
        if entry.get("model") != model or entry.get("outcome") != "quota_day":
            continue
        raw = entry.get("retry_until")
        if not raw:
            continue
        try:
            when = datetime.fromisoformat(raw)
        except ValueError:
            continue
        if latest is None or when > latest:
            latest = when
    if latest is not None and latest > now_utc():
        return latest
    return None


# -- scripts/quota.py support ---------------------------------------------

OUTCOME_KINDS = ["ok", "quota_day", "quota_minute", "unavailable", "not_found", "bad_json", "network", "error"]


def entries_since(start: datetime) -> List[dict]:
    """All ledger entries at or after `start` (an aware datetime), oldest first."""
    result = []
    for entry in _load_entries():
        ts = entry.get("ts")
        if not ts:
            continue
        try:
            when = datetime.fromisoformat(ts)
        except ValueError:
            continue
        if when >= start:
            result.append(entry)
    result.sort(key=lambda e: e["ts"])
    return result


def summarise(entries: List[dict]) -> Dict[str, dict]:
    """Per-model summary: counts by outcome, the latest known limit, and
    whether (and until when, in IST) the model is exhausted."""
    by_model = {}  # type: Dict[str, dict]
    for entry in entries:
        model = entry.get("model", "?")
        stats = by_model.setdefault(model, {"counts": {}, "limit": None, "exhausted_until": None,
                                            "tasks": {}})
        outcome = entry.get("outcome", "error")
        stats["counts"][outcome] = stats["counts"].get(outcome, 0) + 1

        task = entry.get("task", "?")
        task_counts = stats["tasks"].setdefault(task, {})
        task_counts[outcome] = task_counts.get(outcome, 0) + 1

        if entry.get("limit") is not None:
            stats["limit"] = entry["limit"]

        if outcome == "quota_day" and entry.get("retry_until"):
            try:
                when = datetime.fromisoformat(entry["retry_until"])
            except ValueError:
                when = None
            if when and when > now_utc():
                if stats["exhausted_until"] is None or when > stats["exhausted_until"]:
                    stats["exhausted_until"] = when
    return by_model

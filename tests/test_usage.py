"""The usage ledger (app/llm/usage.py): one JSON line per real Gemini API
attempt, so the free tier's shared daily quota (resets at midnight Pacific)
can be tracked across the server, eval runs and scripts/try_*.py, which all
run as separate processes hitting the same quota.

Every test here points the ledger at a tmp_path file; none ever touches the
real .cache/usage.jsonl.
"""

import importlib.util
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

import app.llm.usage as usage


@pytest.fixture(autouse=True)
def _tmp_ledger(monkeypatch, tmp_path):
    """A fresh, empty ledger file and a cold in-memory cache for every test."""
    monkeypatch.setattr(usage, "LEDGER_PATH", tmp_path / "usage.jsonl")
    monkeypatch.setattr(usage, "_cache_entries", None)
    monkeypatch.setattr(usage, "_cache_loaded_at", 0.0)
    yield


def _read_lines():
    if not usage.LEDGER_PATH.exists():
        return []
    return [json.loads(line) for line in usage.LEDGER_PATH.read_text().splitlines() if line.strip()]


def _reset_cache(monkeypatch):
    """As a brand-new process would start: no in-memory cache at all."""
    monkeypatch.setattr(usage, "_cache_entries", None)
    monkeypatch.setattr(usage, "_cache_loaded_at", 0.0)


# -- record ------------------------------------------------------------

def test_record_ok_writes_expected_fields():
    usage.record("assess", "m1", "ok", seconds=1.234)
    entry = _read_lines()[0]
    assert entry["task"] == "assess"
    assert entry["model"] == "m1"
    assert entry["outcome"] == "ok"
    assert entry["seconds"] == 1.234
    assert entry["limit"] is None
    assert entry["retry_until"] is None
    assert datetime.fromisoformat(entry["ts"]).tzinfo is not None  # has a UTC offset


def test_record_failure_with_limit_and_retry_until():
    retry_until = usage.now_utc() + timedelta(seconds=90)
    usage.record("transcribe", "m1", "quota_day", seconds=0.5, limit=20, retry_until=retry_until)
    entry = _read_lines()[0]
    assert entry["outcome"] == "quota_day"
    assert entry["limit"] == 20
    assert datetime.fromisoformat(entry["retry_until"]) == retry_until


def test_record_cache_hit():
    usage.record_cache_hit("reply")
    entry = _read_lines()[0]
    assert entry["task"] == "reply"
    assert entry["model"] == "cache"
    assert entry["outcome"] == "cache"


def test_record_write_failure_does_not_raise(monkeypatch, tmp_path):
    # Parent of the ledger path is itself a plain file, so mkdir() fails.
    blocker = tmp_path / "blocker"
    blocker.write_text("not a directory")
    monkeypatch.setattr(usage, "LEDGER_PATH", blocker / "nested" / "usage.jsonl")
    usage.record("assess", "m1", "ok")  # must not raise


# -- exhausted_until (persistent skip) -----------------------------------

def test_exhausted_until_future_quota_day():
    future = usage.now_utc() + timedelta(minutes=5)
    usage.record("transcribe", "m1", "quota_day", retry_until=future)
    assert usage.exhausted_until("m1") == future


def test_exhausted_until_past_quota_day_is_none():
    past = usage.now_utc() - timedelta(minutes=5)
    usage.record("transcribe", "m1", "quota_day", retry_until=past)
    assert usage.exhausted_until("m1") is None


def test_exhausted_until_ignores_other_models_and_outcomes():
    usage.record("transcribe", "m2", "quota_day", retry_until=usage.now_utc() + timedelta(minutes=5))
    usage.record("transcribe", "m1", "quota_minute", retry_until=usage.now_utc() + timedelta(minutes=5))
    assert usage.exhausted_until("m1") is None


def test_exhausted_until_takes_the_latest_retry_until():
    earlier = usage.now_utc() + timedelta(minutes=5)
    later = usage.now_utc() + timedelta(minutes=50)
    usage.record("transcribe", "m1", "quota_day", retry_until=later)
    usage.record("diagnose", "m1", "quota_day", retry_until=earlier)
    assert usage.exhausted_until("m1") == later


def test_exhausted_until_persists_across_a_fresh_process(monkeypatch):
    """Simulates a new process: client.py's in-memory `_unavailable` dict
    would start empty, but the on-disk ledger still remembers an earlier
    run's quota_day failure, so a cold `exhausted_until` call must see it."""
    future = usage.now_utc() + timedelta(minutes=5)
    usage.record("transcribe", "m1", "quota_day", retry_until=future)
    _reset_cache(monkeypatch)  # as if this were a fresh interpreter
    assert usage.exhausted_until("m1") == future


# -- quota_day_start / PT day boundary ------------------------------------

def test_quota_day_start_is_midnight_pacific():
    # 2026-06-15 10:00 UTC = 2026-06-15 03:00 PDT (UTC-7 in June).
    now = datetime(2026, 6, 15, 10, 0, tzinfo=timezone.utc)
    start = usage.quota_day_start(now)
    assert start == datetime(2026, 6, 15, 0, 0, tzinfo=usage.PACIFIC)


def test_quota_day_start_handles_the_pt_day_boundary():
    # 2026-06-15 06:00 UTC = 2026-06-14 23:00 PDT: still the PREVIOUS PT day,
    # even though it's already the 15th in IST and UTC.
    now = datetime(2026, 6, 15, 6, 0, tzinfo=timezone.utc)
    start = usage.quota_day_start(now)
    assert start.date().isoformat() == "2026-06-14"


# -- entries_since / summarise (used by scripts/quota.py) -----------------

def test_entries_since_excludes_earlier_entries(monkeypatch):
    cutoff = usage.now_utc()
    old_ts = (cutoff - timedelta(hours=1)).isoformat()
    usage.LEDGER_PATH.parent.mkdir(parents=True, exist_ok=True)
    usage.LEDGER_PATH.write_text(json.dumps({"ts": old_ts, "task": "x", "model": "m1", "outcome": "ok",
                                             "seconds": 0, "limit": None, "retry_until": None}) + "\n")
    _reset_cache(monkeypatch)
    usage.record("transcribe", "m1", "ok")
    entries = usage.entries_since(cutoff)
    assert len(entries) == 1
    assert entries[0]["task"] == "transcribe"


def test_summarise_counts_limit_and_exhaustion():
    usage.record("transcribe", "m1", "ok", seconds=1)
    usage.record("transcribe", "m1", "ok", seconds=1)
    usage.record("transcribe", "m1", "quota_day", seconds=0.1, limit=20,
                 retry_until=usage.now_utc() + timedelta(minutes=30))
    usage.record("diagnose", "m2", "bad_json", seconds=0.1)
    usage.record_cache_hit("reply")

    by_model = usage.summarise(usage.entries_since(usage.now_utc() - timedelta(hours=1)))

    assert by_model["m1"]["counts"] == {"ok": 2, "quota_day": 1}
    assert by_model["m1"]["limit"] == 20
    assert by_model["m1"]["exhausted_until"] is not None
    assert by_model["m2"]["counts"] == {"bad_json": 1}
    assert by_model["cache"]["counts"] == {"cache": 1}
    assert by_model["m1"]["tasks"]["transcribe"] == {"ok": 2, "quota_day": 1}


# -- scripts/quota.py (the CLI itself) ------------------------------------

def _load_quota_script():
    path = Path(__file__).resolve().parent.parent / "scripts" / "quota.py"
    spec = importlib.util.spec_from_file_location("quota_script", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_quota_script_handles_empty_ledger(monkeypatch, capsys):
    monkeypatch.setattr("sys.argv", ["quota.py"])
    _load_quota_script().main()
    out = capsys.readouterr().out
    assert "No real API attempts recorded" in out
    assert "Cache hits (calls saved): 0" in out


def test_quota_script_summarises_a_fixture_ledger(monkeypatch, capsys):
    usage.record("transcribe", "m1", "ok", seconds=1.0)
    usage.record("transcribe", "m1", "quota_day", seconds=0.2, limit=20,
                 retry_until=usage.now_utc() + timedelta(minutes=15))
    usage.record_cache_hit("reply")

    monkeypatch.setattr("sys.argv", ["quota.py", "--by-task"])
    _load_quota_script().main()
    out = capsys.readouterr().out
    assert "m1" in out
    assert "20" in out
    assert "IST" in out  # the exhausted-until column
    assert "Cache hits (calls saved): 1" in out
    assert "By task:" in out


def test_quota_script_hours_window(monkeypatch, capsys):
    old = usage.now_utc() - timedelta(hours=5)
    usage.LEDGER_PATH.parent.mkdir(parents=True, exist_ok=True)
    usage.LEDGER_PATH.write_text(json.dumps({"ts": old.isoformat(), "task": "x", "model": "m1", "outcome": "ok",
                                             "seconds": 0, "limit": None, "retry_until": None}) + "\n")

    monkeypatch.setattr("sys.argv", ["quota.py", "--hours", "1"])
    _load_quota_script().main()
    out = capsys.readouterr().out
    assert "No real API attempts recorded" in out  # the 5h-old entry is outside a 1h window

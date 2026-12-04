"""Model fallback chains: a model that is out of daily quota, overloaded or
retired must not stall a request — the client should skip to the next model
in the task's chain, and remember not to retry a dead model too soon.

No network calls: `client._get_client` is monkeypatched to a fake whose
`models.generate_content` replays a scripted outcome per model, built from
realistic `google.genai.errors` objects (see `.venv/.../google/genai/errors.py`
for how `ClientError`/`ServerError` wrap the raw API response JSON).
"""

import time
from datetime import timedelta

import httpx
import pytest
from google.genai import errors

import app.llm.client as client
import app.llm.usage as usage
from app.config import settings

TASK = "assess"  # any task name present in settings.chains; its prompt text is stubbed below


# -- realistic error bodies ------------------------------------------------

def _daily_quota_error():
    body = {
        "error": {
            "code": 429,
            "message": "Resource has been exhausted (e.g. check quota).",
            "status": "RESOURCE_EXHAUSTED",
            "details": [
                {
                    "@type": "type.googleapis.com/google.rpc.QuotaFailure",
                    "violations": [
                        {
                            "quotaMetric": "generativelanguage.googleapis.com/generate_requests_per_model",
                            "quotaId": "GenerateRequestsPerDayPerProjectPerModel-FreeTier",
                            "quotaValue": "20",
                        }
                    ],
                },
                {"@type": "type.googleapis.com/google.rpc.RetryInfo", "retryDelay": "2867s"},
            ],
        }
    }
    return errors.ClientError(429, body, response=None)


def _minute_quota_error():
    body = {
        "error": {
            "code": 429,
            "message": "Resource has been exhausted (e.g. check quota).",
            "status": "RESOURCE_EXHAUSTED",
            "details": [
                {
                    "@type": "type.googleapis.com/google.rpc.QuotaFailure",
                    "violations": [
                        {"quotaId": "GenerateRequestsPerMinutePerProjectPerModel-FreeTier", "quotaValue": "15"}
                    ],
                },
                {"@type": "type.googleapis.com/google.rpc.RetryInfo", "retryDelay": "3s"},
            ],
        }
    }
    return errors.ClientError(429, body, response=None)


def _server_error(code=503):
    body = {"error": {"code": code, "message": "The service is currently unavailable.", "status": "UNAVAILABLE"}}
    return errors.ServerError(code, body, response=None)


def _deadline_exceeded_error():
    """A 504 from the API itself (not a client-side timeout): seen live on
    eval's real_q3 case - diagnose timed out server-side and, before this fix,
    was misclassified as "other" (immediate LLMError, no fallback)."""
    body = {"error": {"code": 504, "message": "Deadline expired before operation could complete.",
                      "status": "DEADLINE_EXCEEDED"}}
    return errors.ServerError(504, body, response=None)


def _not_found_error():
    body = {
        "error": {
            "code": 404,
            "message": "models/gemini-made-up is not found for API version v1beta, or is no longer available.",
            "status": "NOT_FOUND",
        }
    }
    return errors.ClientError(404, body, response=None)


def _bad_request_error():
    body = {"error": {"code": 400, "message": "Invalid value for request field.", "status": "INVALID_ARGUMENT"}}
    return errors.ClientError(400, body, response=None)


def _bad_request_with_not_found_wording():
    """code 400, but the message happens to contain "not found" - must NOT be
    reclassified as the permanent not_found case (that is for code 404, or a
    message saying the model is "no longer available")."""
    body = {"error": {"code": 400, "message": "The requested resource was not found in this context.",
                      "status": "INVALID_ARGUMENT"}}
    return errors.ClientError(400, body, response=None)


# -- fakes -------------------------------------------------------------

class _FakeResponse:
    def __init__(self, text):
        self.text = text


class _FakeModels:
    """Replays `script[model]` outcomes (exceptions or JSON strings) in order.
    A call to a model with no outcomes left is a test bug, not a model failure."""

    def __init__(self, script):
        self.script = {model: list(outcomes) for model, outcomes in script.items()}
        self.calls = []

    def generate_content(self, model, contents, config):
        self.calls.append(model)
        outcomes = self.script.get(model)
        if not outcomes:
            raise AssertionError(f"unexpected call to {model}")
        outcome = outcomes.pop(0)
        if isinstance(outcome, Exception):
            raise outcome
        return _FakeResponse(outcome)


class _FakeClient:
    def __init__(self, script):
        self.models = _FakeModels(script)


def _patch(monkeypatch, script, chain):
    monkeypatch.setitem(settings.chains, TASK, chain)
    monkeypatch.setattr(client, "render_prompt", lambda task, variables: "PROMPT")
    fake = _FakeClient(script)
    monkeypatch.setattr(client, "_get_client", lambda: fake)
    sleeps = []
    monkeypatch.setattr(client.time, "sleep", lambda seconds: sleeps.append(seconds))
    return fake, sleeps


def _call():
    return client.generate_json(TASK, {}, light=True)


@pytest.fixture(autouse=True)
def _reset_unavailable(monkeypatch, tmp_path):
    client._unavailable.clear()
    # Every test gets its own ledger file and a cold in-memory usage cache,
    # so this (mocked, no-network) test run never writes to or reads from
    # the real .cache/usage.jsonl.
    monkeypatch.setattr(usage, "LEDGER_PATH", tmp_path / "usage.jsonl")
    monkeypatch.setattr(usage, "_cache_entries", None)
    monkeypatch.setattr(usage, "_cache_loaded_at", 0.0)
    yield
    client._unavailable.clear()


# -- 1. daily quota -------------------------------------------------------

def test_daily_quota_falls_back_to_next_model(monkeypatch):
    fake, _ = _patch(monkeypatch, {"m1": [_daily_quota_error()], "m2": ['{"ok": 1}']}, ["m1", "m2"])
    result = _call()
    assert result == {"ok": 1}
    assert fake.models.calls == ["m1", "m2"]
    assert "m1" in client._unavailable
    assert client._unavailable["m1"] > time.monotonic()


# -- 2. exhausted model is skipped without being called --------------------

def test_second_call_skips_exhausted_model(monkeypatch):
    fake, _ = _patch(monkeypatch, {"m2": ['{"ok": 2}']}, ["m1", "m2"])  # m1 has no script: calling it fails the test
    client._mark_unavailable("m1", time.monotonic() + 999)
    result = _call()
    assert result == {"ok": 2}
    assert fake.models.calls == ["m2"]


# -- 3. per-minute quota: retry same model once -----------------------------

def test_per_minute_quota_retries_same_model(monkeypatch):
    fake, sleeps = _patch(monkeypatch, {"m1": [_minute_quota_error(), '{"ok": 1}']}, ["m1", "m2"])
    result = _call()
    assert result == {"ok": 1}
    assert fake.models.calls == ["m1", "m1"]
    assert sleeps == [3.0]
    assert "m1" not in client._unavailable


# -- 4. 503 -> next model -------------------------------------------------

def test_503_falls_back_to_next_model(monkeypatch):
    fake, _ = _patch(monkeypatch, {"m1": [_server_error(503)], "m2": ['{"ok": 1}']}, ["m1", "m2"])
    result = _call()
    assert result == {"ok": 1}
    assert "m1" in client._unavailable
    deadline = client._unavailable["m1"]
    assert time.monotonic() < deadline < time.monotonic() + 61


# -- 4b. 504 (API-side deadline, not a local timeout) -> next model ---------

def test_504_falls_back_to_next_model(monkeypatch):
    fake, _ = _patch(monkeypatch, {"m1": [_deadline_exceeded_error()], "m2": ['{"ok": 1}']}, ["m1", "m2"])
    result = _call()
    assert result == {"ok": 1}
    assert "m1" in client._unavailable
    deadline = client._unavailable["m1"]
    assert time.monotonic() < deadline < time.monotonic() + 61


# -- 5. 404 -> next model, permanently unavailable --------------------------

def test_404_marks_model_permanently_unavailable(monkeypatch):
    fake, _ = _patch(monkeypatch, {"m1": [_not_found_error()], "m2": ['{"ok": 1}']}, ["m1", "m2"])
    result = _call()
    assert result == {"ok": 1}
    assert client._unavailable["m1"] == float("inf")


# -- 6. other 4xx -> immediate LLMError, no fallback -----------------------

def test_other_4xx_raises_immediately(monkeypatch):
    fake, _ = _patch(monkeypatch, {"m1": [_bad_request_error()]}, ["m1", "m2"])  # m2 has no script
    with pytest.raises(client.LLMError):
        _call()
    assert fake.models.calls == ["m1"]
    assert "m1" not in client._unavailable


# -- 6b. "not found" wording alone (not code 404) is not reclassified -------

def test_400_with_not_found_wording_is_not_reclassified(monkeypatch):
    fake, _ = _patch(monkeypatch, {"m1": [_bad_request_with_not_found_wording()]}, ["m1", "m2"])
    with pytest.raises(client.LLMError):
        _call()
    assert fake.models.calls == ["m1"]
    assert "m1" not in client._unavailable


# -- 6c. network error (connect/timeout) -> next model, cooled down ---------

def test_network_error_falls_back_to_next_model(monkeypatch):
    fake, _ = _patch(monkeypatch, {"m1": [httpx.ConnectError("boom")], "m2": ['{"ok": 1}']}, ["m1", "m2"])
    result = _call()
    assert result == {"ok": 1}
    assert "m1" in client._unavailable
    deadline = client._unavailable["m1"]
    assert time.monotonic() < deadline < time.monotonic() + 61


def test_timeout_falls_back_to_next_model(monkeypatch):
    fake, _ = _patch(monkeypatch, {"m1": [httpx.ReadTimeout("slow")], "m2": ['{"ok": 1}']}, ["m1", "m2"])
    result = _call()
    assert result == {"ok": 1}
    assert "m1" in client._unavailable


# -- 7. bad JSON then good JSON on the same model ---------------------------

def test_bad_json_then_good_json_same_model(monkeypatch):
    fake, _ = _patch(monkeypatch, {"m1": ["not-json{", '{"ok": 1}']}, ["m1", "m2"])
    result = _call()
    assert result == {"ok": 1}
    assert fake.models.calls == ["m1", "m1"]
    assert "m1" not in client._unavailable


# -- 8. every model fails ---------------------------------------------------

def test_all_models_failing_raises_named_llm_error(monkeypatch):
    # Each model is overloaded on both the first pass and the retry pass.
    _patch(monkeypatch, {"m1": [_server_error(503), _server_error(503)],
                         "m2": [_server_error(503), _server_error(503)]}, ["m1", "m2"])
    with pytest.raises(client.LLMError) as excinfo:
        _call()
    assert TASK in str(excinfo.value)


def test_transient_failures_get_one_retry_pass(monkeypatch):
    # Both overloaded at first; m1 recovers by the retry pass despite its cooldown.
    _patch(monkeypatch, {"m1": [_server_error(503), '{"ok": 1}'], "m2": [_server_error(503)]}, ["m1", "m2"])
    assert _call() == {"ok": 1}


def test_daily_quota_is_not_retried(monkeypatch):
    fake, _ = _patch(monkeypatch, {"m1": [_daily_quota_error()], "m2": [_server_error(503), '{"ok": 2}']},
                     ["m1", "m2"])
    assert _call() == {"ok": 2}  # only m2 (transient) is retried; m1 stays benched


# -- 9. record_calls ---------------------------------------------------------

def test_record_calls_captures_model_and_fallbacks(monkeypatch):
    fake, _ = _patch(monkeypatch, {"m1": [_daily_quota_error()], "m2": ['{"ok": 1}']}, ["m1", "m2"])

    result = _call()  # outside any record_calls context
    assert result == {"ok": 1}
    assert client._call_log.get() is None  # nothing recorded without a context

    fake.models.script["m2"] = ['{"ok": 2}']  # m1 is now unavailable from the call above
    with client.record_calls() as log:
        result2 = _call()
    assert result2 == {"ok": 2}
    assert len(log) == 1
    assert log[0]["model"] == "m2"
    assert log[0]["fallbacks"] == ["m1"]
    assert log[0]["cached"] is False


# -- 10. dev cache survives a fallback --------------------------------------

def test_cache_reuses_answer_from_fallback_model(monkeypatch, tmp_path):
    fake, _ = _patch(monkeypatch, {"m1": [_daily_quota_error()], "m2": ['{"ok": 1}']}, ["m1", "m2"])
    monkeypatch.setattr(client, "CACHE_DIR", tmp_path / ".cache" / "llm")
    monkeypatch.setenv("LLM_CACHE", "1")

    first = _call()
    assert first == {"ok": 1}
    assert fake.models.calls == ["m1", "m2"]

    second = _call()  # must not touch the fake at all
    assert second == {"ok": 1}
    assert fake.models.calls == ["m1", "m2"]


# -- 11. usage ledger: one line per real attempt ----------------------------

def _ledger_lines():
    import json
    if not usage.LEDGER_PATH.exists():
        return []
    return [json.loads(line) for line in usage.LEDGER_PATH.read_text().splitlines() if line.strip()]


def test_each_attempt_is_logged_to_the_usage_ledger(monkeypatch):
    _patch(monkeypatch, {"m1": [_daily_quota_error()], "m2": ['{"ok": 1}']}, ["m1", "m2"])
    _call()
    outcomes = [(entry["model"], entry["outcome"]) for entry in _ledger_lines()]
    assert outcomes == [("m1", "quota_day"), ("m2", "ok")]
    quota_entry = _ledger_lines()[0]
    assert quota_entry["limit"] == 20  # from the fixture's quotaValue "20"
    assert quota_entry["retry_until"] is not None


def test_cache_hit_logged_as_cache_outcome(monkeypatch, tmp_path):
    fake, _ = _patch(monkeypatch, {"m1": ['{"ok": 1}']}, ["m1", "m2"])
    monkeypatch.setattr(client, "CACHE_DIR", tmp_path / ".cache" / "llm")
    monkeypatch.setenv("LLM_CACHE", "1")

    _call()
    _call()  # served from cache
    outcomes = [entry["outcome"] for entry in _ledger_lines()]
    assert outcomes == ["ok", "cache"]
    assert _ledger_lines()[1]["model"] == "cache"


# -- 12. persistent skip: a daily-quota failure recorded by an earlier
# process is still honoured by a fresh one, where `_unavailable` starts empty.

def test_persistent_skip_across_a_fresh_process(monkeypatch):
    fake, _ = _patch(monkeypatch, {"m2": ['{"ok": 2}']}, ["m1", "m2"])  # m1 has no script
    # Simulate a daily-quota failure recorded by an EARLIER process (a
    # different server run, or an eval script): written straight to the
    # ledger, never through this process's `_unavailable` dict.
    usage.record("transcribe", "m1", "quota_day", retry_until=usage.now_utc() + timedelta(minutes=30))
    assert "m1" not in client._unavailable  # this (fresh) process never marked it itself

    result = _call()
    assert result == {"ok": 2}
    assert fake.models.calls == ["m2"]  # m1 was skipped without being called
    assert "m1" in client._unavailable  # and is now cached locally too, for next time

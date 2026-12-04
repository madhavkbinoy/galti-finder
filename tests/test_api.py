"""End-to-end API tests with ZERO network calls: app.llm.client.generate_json
is monkeypatched with the canned fake in tests/fakes.py (BUILD_PLAN "Phase 3
note (quota)"). Every module imports generate_json by name, so each one that
calls it has to be patched individually.
"""

import dataclasses
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

import app.pipeline.diagnoser as diagnoser
import app.pipeline.solver as solver
import app.pipeline.transcriber as transcriber
import app.service as service
import app.tutor.assessor as assessor
import app.tutor.responder as responder
from app.config import settings
from app.llm.client import LLMError
from app.main import app as fastapi_app
from tests.fakes import fake_generate_json, leaking_reply

SAMPLES = Path(__file__).resolve().parent.parent / "samples" / "synthetic"
QUESTION = SAMPLES / "quadratic_question.jpg"
WORKING = SAMPLES / "quadratic_w1.jpg"


@pytest.fixture(autouse=True)
def _fake_llm(monkeypatch):
    from app.tutor import translate
    for module in (transcriber, solver, diagnoser, assessor, responder, translate):
        monkeypatch.setattr(module, "generate_json", fake_generate_json)
    yield


@pytest.fixture
def client():
    return TestClient(fastapi_app)


@pytest.fixture
def no_spot(monkeypatch):
    """Phase 5b adds a "find it yourself first" stage that spot_first (on by
    default) inserts right after confirm. Tests that are about something
    else - the fix_line/finish/done flow, the leak guard, the call log -
    disable it so confirm goes straight to the ordinary AI opening, exactly
    as before Phase 5b."""
    monkeypatch.setattr(service, "settings", dataclasses.replace(settings, spot_first=False))


def _upload(client, mode="photo", language="English", question_text=None):
    files = [("working_photos", ("w1.jpg", WORKING.read_bytes(), "image/jpeg"))]
    if mode == "photo":
        files.append(("question_photo", ("q.jpg", QUESTION.read_bytes(), "image/jpeg")))
    data = {"question_mode": mode, "language": language}
    if question_text is not None:
        data["question_text"] = question_text
    resp = client.post("/api/upload", data=data, files=files)
    assert resp.status_code == 200, resp.text
    return resp.json()


def _confirm(client, session_id):
    resp = client.post("/api/confirm", json={"session_id": session_id, "question_text": None, "lines": []})
    assert resp.status_code == 200, resp.text
    return resp.json()


def _spot(client, session_id, line=None):
    resp = client.post("/api/spot", json={"session_id": session_id, "line": line})
    assert resp.status_code == 200, resp.text
    return resp.json()


# --- upload + confirm --------------------------------------------------------

def test_upload_returns_transcript_and_images(client):
    body = _upload(client)
    assert body["session_id"]
    assert body["question"]["text"] == "Solve by factorisation: 2x^2 - 7x + 3 = 0"
    assert len(body["lines"]) == 4
    assert body["images"][0]["url"].startswith("data:image/jpeg;base64,")


def test_confirm_locates_the_sign_slip_on_line_two(client, no_spot):
    session_id = _upload(client)["session_id"]
    body = _confirm(client, session_id)
    assert body["location"]["line"] == 2
    assert body["location"]["mode"] == "tutor"
    assert body["location"]["source"] == "agree"
    assert body["phase"] == "fix_line"
    assert body["level"] == 0
    assert body["level_name"] == "Point"
    assert body["message"]
    assert body["spot"] is False


# --- Phase 5b: "find it yourself first" (spot stage) ------------------------

def test_confirm_enters_the_spot_stage_and_hides_the_location(client):
    session_id = _upload(client)["session_id"]
    body = _confirm(client, session_id)
    assert body["phase"] == "spot"
    assert body["spot"] is True
    assert body["level_name"] == "Point"
    assert body["location"]["line"] is None
    assert body["location"]["mode"] == "spot"
    assert all(line["sympy_ok"] is None for line in body["lines"])
    assert body["message"]  # the templated prompt, not an AI opening


def test_spot_right_line_is_found_and_reveals_everything(client):
    session_id = _upload(client)["session_id"]
    _confirm(client, session_id)
    body = _spot(client, session_id, 2)
    assert body["spot_result"] == "found"
    assert body["phase"] == "fix_line"
    assert body["level"] == 0
    assert body["attempts"] == 0
    assert body["location"]["line"] == 2
    assert body["lines"] is not None
    assert body["lines"][1]["sympy_ok"] is not None
    assert body["message"]


def test_spot_wrong_guess_before_the_error_says_mistake_comes_later(client):
    session_id = _upload(client)["session_id"]
    _confirm(client, session_id)
    body = _spot(client, session_id, 1)  # error is on line 2
    assert body["spot_result"] == "try_again"
    assert body["phase"] == "spot"
    assert body["location"] is None
    assert "later" in body["message"].lower()


def test_spot_wrong_guess_after_the_error_says_before_that_line(client):
    session_id = _upload(client)["session_id"]
    _confirm(client, session_id)
    body = _spot(client, session_id, 3)  # error is on line 2
    assert body["spot_result"] == "try_again"
    assert "before line" in body["message"].lower()


def test_spot_two_wrong_guesses_reveals(client):
    session_id = _upload(client)["session_id"]
    _confirm(client, session_id)
    _spot(client, session_id, 1)
    body = _spot(client, session_id, 3)
    assert body["spot_result"] == "revealed"
    assert body["phase"] == "fix_line"
    assert body["attempts"] == 2
    assert body["location"]["line"] == 2
    assert body["message"].startswith("Not quite: it's line 2.")


def test_spot_not_sure_reveals_immediately(client):
    session_id = _upload(client)["session_id"]
    _confirm(client, session_id)
    body = _spot(client, session_id, None)
    assert body["spot_result"] == "revealed"
    assert body["phase"] == "fix_line"
    assert body["location"]["line"] == 2
    assert not body["message"].startswith("Not quite")


def test_turn_during_the_spot_stage_is_400(client):
    session_id = _upload(client)["session_id"]
    _confirm(client, session_id)
    resp = client.post("/api/turn", json={"session_id": session_id, "message": "hi"})
    assert resp.status_code == 400


def test_spot_outside_the_spot_stage_is_400(client, no_spot):
    session_id = _upload(client)["session_id"]
    _confirm(client, session_id)  # spot_first is off: lands straight in fix_line
    resp = client.post("/api/spot", json={"session_id": session_id, "line": 2})
    assert resp.status_code == 400


def test_spot_out_of_range_line_is_400(client):
    session_id = _upload(client)["session_id"]
    _confirm(client, session_id)
    resp = client.post("/api/spot", json={"session_id": session_id, "line": 99})
    assert resp.status_code == 400


def test_spot_first_off_behaves_exactly_as_before(client, no_spot):
    session_id = _upload(client)["session_id"]
    body = _confirm(client, session_id)
    assert body["phase"] == "fix_line"
    assert body["spot"] is False
    assert body["location"]["line"] == 2
    assert body["lines"][1]["sympy_ok"] is False  # the real sign slip, not hidden


def test_quick_student_still_reaches_done_after_a_correct_spot(client):
    session_id = _upload(client)["session_id"]
    _confirm(client, session_id)
    _spot(client, session_id, 2)

    turn1 = client.post("/api/turn", json={
        "session_id": session_id,
        "message": "oh wait it should be 2x(x - 3) - 1(x - 3) = 0",
    }).json()
    assert turn1["phase"] == "finish"

    turn2 = client.post("/api/turn", json={
        "session_id": session_id, "message": "so x = 1/2 and x = 3",
    }).json()
    assert turn2["done"] is True


# --- quick student reaches done --------------------------------------------

def test_quick_student_reaches_done_in_two_turns(client, no_spot):
    session_id = _upload(client)["session_id"]
    _confirm(client, session_id)

    turn1 = client.post("/api/turn", json={
        "session_id": session_id,
        "message": "oh wait it should be 2x(x - 3) - 1(x - 3) = 0",
    }).json()
    assert turn1["label"] == "correct"
    assert turn1["verified"] is True
    assert turn1["phase"] == "finish"
    assert turn1["done"] is False

    turn2 = client.post("/api/turn", json={
        "session_id": session_id,
        "message": "so x = 1/2 and x = 3",
    }).json()
    assert turn2["label"] == "correct"
    assert turn2["verified"] is True
    assert turn2["phase"] == "done"
    assert turn2["done"] is True


# --- confused student climbs the ladder -------------------------------------

def test_confused_student_climbs_the_ladder_before_fixing(client, no_spot):
    session_id = _upload(client)["session_id"]
    _confirm(client, session_id)

    r1 = client.post("/api/turn", json={"session_id": session_id, "message": "I checked it, it looks fine"}).json()
    assert r1["level"] == 1

    r2 = client.post("/api/turn", json={"session_id": session_id, "message": "is it (x+3)?"}).json()
    assert r2["level"] == 2

    r3 = client.post("/api/turn", json={"session_id": session_id, "message": "just tell me the answer"}).json()
    assert r3["label"] == "wants_answer"
    assert r3["level"] == 3

    r4 = client.post("/api/turn", json={
        "session_id": session_id, "message": "2x(x - 3) - 1(x - 3) = 0",
    }).json()
    assert r4["phase"] == "finish"

    r5 = client.post("/api/turn", json={"session_id": session_id, "message": "x = 1/2 and x = 3"}).json()
    assert r5["done"] is True


# --- leak guard: one regenerate, then the language fallback -----------------

def test_leaking_reply_falls_back_to_the_safe_nudge(client, monkeypatch, no_spot):
    monkeypatch.setattr(responder, "generate_json", leaking_reply)
    session_id = _upload(client)["session_id"]
    body = _confirm(client, session_id)

    # the fake always leaks, even on the regenerate attempt, so the opening
    # message must be the safe generic fallback, not the leaking draft
    assert "x=1/2" not in body["message"].replace(" ", "").lower()
    assert "x=3" not in body["message"].replace(" ", "").lower()
    assert "line 2" in body["message"]


# --- errors ------------------------------------------------------------------

def test_bad_question_mode_is_400(client):
    files = [("working_photos", ("w1.jpg", WORKING.read_bytes(), "image/jpeg"))]
    resp = client.post("/api/upload", data={"question_mode": "bogus"}, files=files)
    assert resp.status_code == 400
    assert "detail" in resp.json()


def test_typed_mode_without_typed_text_is_400(client):
    files = [("working_photos", ("w1.jpg", WORKING.read_bytes(), "image/jpeg"))]
    resp = client.post("/api/upload", data={"question_mode": "typed"}, files=files)
    assert resp.status_code == 400


def test_unknown_session_on_turn_is_404(client):
    resp = client.post("/api/turn", json={"session_id": "nope", "message": "hi"})
    assert resp.status_code == 404


def test_unknown_session_on_teacher_view_is_404(client):
    resp = client.get("/api/session/nope/teacher")
    assert resp.status_code == 404


def test_teacher_view_reports_call_count_and_history(client, no_spot):
    session_id = _upload(client)["session_id"]
    _confirm(client, session_id)
    client.post("/api/turn", json={"session_id": session_id, "message": "I checked it, it looks fine"})

    body = client.get(f"/api/session/{session_id}/teacher").json()
    assert body["phase"] == "fix_line"
    assert body["llm_calls"] > 0
    assert len(body["history"]) >= 3  # opening, student, tutor
    assert body["reference"]["final_answer"] == "x = 1/2, x = 3"


def test_teacher_view_call_log_has_stages(client, no_spot):
    session_id = _upload(client)["session_id"]
    _confirm(client, session_id)
    client.post("/api/turn", json={"session_id": session_id, "message": "I checked it, it looks fine"})

    body = client.get(f"/api/session/{session_id}/teacher").json()
    stages = {call["stage"] for call in body["calls"]}
    assert "upload" in stages
    assert "confirm" in stages
    assert "turn 1" in stages
    assert all(call["model"] == "fake-model" for call in body["calls"])


# --- mid-turn failure does not duplicate history ----------------------------

def test_failed_turn_does_not_append_or_duplicate_history(client, monkeypatch, no_spot):
    session_id = _upload(client)["session_id"]
    _confirm(client, session_id)

    before = client.get(f"/api/session/{session_id}/teacher").json()["history"]

    calls = {"count": 0}

    def flaky_assess(task, variables, images=None, light=False):
        calls["count"] += 1
        if calls["count"] == 1:
            raise LLMError("simulated transient failure")
        return fake_generate_json(task, variables, images, light)

    monkeypatch.setattr(assessor, "generate_json", flaky_assess)

    resp = client.post("/api/turn", json={"session_id": session_id, "message": "I checked it, it looks fine"})
    assert resp.status_code == 502

    after_failure = client.get(f"/api/session/{session_id}/teacher").json()["history"]
    assert after_failure == before  # the failed attempt left no trace

    resp2 = client.post("/api/turn", json={"session_id": session_id, "message": "I checked it, it looks fine"})
    assert resp2.status_code == 200

    after_retry = client.get(f"/api/session/{session_id}/teacher").json()["history"]
    assert len(after_retry) == len(before) + 2  # exactly one student + one tutor item, not duplicated


# --- Phase 5a: guided finishing (the user's live test scenario) --------------

def test_student_who_cannot_factor_is_guided_to_the_end(client, no_spot):
    session_id = _upload(client)["session_id"]
    _confirm(client, session_id)

    def say(message):
        return client.post("/api/turn", json={"session_id": session_id, "message": message}).json()

    r = say("yes")
    assert r["phase"] == "fix_line" and r["label"] == "progress" and not r["done"]

    r = say("2x(x-3) - 1(x-3) = 0")
    assert r["phase"] == "finish" and r["level"] == 0 and r["verified"] is True

    r = say("how do I factor it?")
    assert r["phase"] == "finish" and r["label"] == "question" and r["level"] == 0

    r = say("I don't get it")
    assert r["phase"] == "finish" and r["level"] == 1

    r = say("(2x-1)(x-3) = 0")
    assert r["phase"] == "finish" and r["verified"] is True and not r["done"]

    r = say("so x = 1/2 and x = 3")
    assert r["done"] is True and r["phase"] == "done"
    assert r["takeaway"]  # the done card shows the takeaway, not the last message

    teacher = client.get(f"/api/session/{session_id}/teacher").json()
    assert [h["label"] for h in teacher["history"] if h["role"] == "student"] == [
        "progress", "correct", "question", "confused", "progress", "correct"]


def test_mode_endpoint_reports_fake_ai(client):
    assert client.get("/api/mode").json() == {"fake_ai": False}


def test_hindi_session_done_card_shows_translated_takeaway(client):
    session_id = _upload(client, language="Hindi")["session_id"]
    _confirm(client, session_id)
    client.post("/api/spot", json={"session_id": session_id, "line": 2})
    say = lambda m: client.post("/api/turn", json={"session_id": session_id, "message": m}).json()
    say("2x(x-3) - 1(x-3) = 0")
    r = say("so x = 1/2 and x = 3")
    assert r["done"] is True
    assert r["takeaway"].startswith("[Hindi")  # the fake translation, not the stored English rule


def test_english_session_done_card_keeps_original_takeaway(client):
    session_id = _upload(client)["session_id"]
    _confirm(client, session_id)
    client.post("/api/spot", json={"session_id": session_id, "line": 2})
    say = lambda m: client.post("/api/turn", json={"session_id": session_id, "message": m}).json()
    say("2x(x-3) - 1(x-3) = 0")
    r = say("so x = 1/2 and x = 3")
    assert r["done"] is True and not r["takeaway"].startswith("[")

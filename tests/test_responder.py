from app.models import Diagnosis, Directive, ErrorLocation, Line, Reference, SessionState, Transcript
from app.tutor import responder


def _state() -> SessionState:
    transcript = Transcript(question_text="Q", question_source="photo",
                            lines=[Line(index=1, written="2x = 6", image_id="w1")])
    return SessionState(id="s", mode="photo", images=[], transcript=transcript, reference=Reference(),
                        diagnosis=Diagnosis(takeaway="Never divide by a variable."),
                        location=ErrorLocation(line=1, mode="tutor"))


def _captured_takeaway(monkeypatch, situation, level=4, phase="fix_line"):
    seen = {}

    def fake_generate_json(task, variables, images=None, light=False):
        seen.update(variables)
        return {"plan": {}, "message": "ok"}

    monkeypatch.setattr(responder, "generate_json", fake_generate_json)
    responder.respond(_state(), Directive(level=level, phase=phase, situation=situation), "msg")
    return seen["takeaway"]


def test_takeaway_is_hidden_until_the_problem_is_solved(monkeypatch):
    for situation in ("opening", "still_wrong", "wants_answer", "fixed", "progress"):
        assert "Never divide" not in _captured_takeaway(monkeypatch, situation)


def test_takeaway_is_given_once_solved(monkeypatch):
    assert _captured_takeaway(monkeypatch, "solved", phase="done") == "Never divide by a variable."

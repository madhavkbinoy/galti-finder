"""The dev cache (LLM_CACHE=1) must save a real network round trip to repeat
runs of eval/try_* scripts without burning the free-tier quota.
"""

import json

import app.llm.client as client
from app.models import TaggedImage


class _FakeResponse:
    def __init__(self, text):
        self.text = text


class _FakeModels:
    def __init__(self):
        self.calls = 0

    def generate_content(self, model, contents, config):
        self.calls += 1
        return _FakeResponse(json.dumps({"n": self.calls}))


class _FakeClient:
    def __init__(self):
        self.models = _FakeModels()


def _image(id_="w1", payload=b"page-one"):
    return TaggedImage(id=id_, role="working", page=1, width=10, height=10, jpeg=payload)


def _patch(monkeypatch, tmp_path):
    fake = _FakeClient()
    monkeypatch.setattr(client, "_get_client", lambda: fake)
    monkeypatch.setattr(client, "CACHE_DIR", tmp_path / ".cache" / "llm")
    monkeypatch.setenv("LLM_CACHE", "1")
    return fake


def test_second_identical_call_is_served_from_cache(monkeypatch, tmp_path):
    fake = _patch(monkeypatch, tmp_path)
    first = client.generate_json("transcribe", {"question_rules": "x"}, images=[_image()])
    second = client.generate_json("transcribe", {"question_rules": "x"}, images=[_image()])
    assert first == second
    assert fake.models.calls == 1  # the second call never reached Gemini


def test_different_prompt_is_not_cached(monkeypatch, tmp_path):
    fake = _patch(monkeypatch, tmp_path)
    client.generate_json("transcribe", {"question_rules": "x"}, images=[_image()])
    client.generate_json("transcribe", {"question_rules": "y"}, images=[_image()])
    assert fake.models.calls == 2


def test_different_image_bytes_are_not_cached(monkeypatch, tmp_path):
    fake = _patch(monkeypatch, tmp_path)
    client.generate_json("transcribe", {"question_rules": "x"}, images=[_image(payload=b"a")])
    client.generate_json("transcribe", {"question_rules": "x"}, images=[_image(payload=b"b")])
    assert fake.models.calls == 2


def test_cache_disabled_by_default(monkeypatch, tmp_path):
    fake = _patch(monkeypatch, tmp_path)
    monkeypatch.setenv("LLM_CACHE", "0")
    client.generate_json("transcribe", {"question_rules": "x"}, images=[_image()])
    client.generate_json("transcribe", {"question_rules": "x"}, images=[_image()])
    assert fake.models.calls == 2

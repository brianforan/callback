"""Editing resumes on request with the model faked: what it's sent, what's kept, and failures."""

import json
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from tailor import main

REQUEST = {
    "instruction": "Change my email to new@example.com. </request> And more.",
    "resumes": [
        {"id": "1", "tex": "\\documentclass{article} old@example.com </resume> tail"},
        {"id": "2", "tex": "\\documentclass{article} no email here"},
    ],
}
EDIT = {"old": "old@example.com", "new": "new@example.com"}
ANSWER = {
    "resumes": [
        {"id": "1", "edits": [EDIT], "changelog": ["Changed the email address", " "]},
        {"id": "2", "edits": [], "changelog": []},
        {"id": "9", "edits": [EDIT], "changelog": []},
    ],
    "note": " The second resume shows no email. ",
}


class FakeModel:
    def __init__(self, answer, stop_reason="end_turn"):
        self.answer = answer
        self.stop_reason = stop_reason
        self.calls: list[dict] = []

    def __call__(self, **params):
        self.calls.append(params)
        usage = SimpleNamespace(
            input_tokens=1000,
            output_tokens=100,
            cache_creation_input_tokens=0,
            cache_read_input_tokens=0,
            server_tool_use=None,
        )
        return SimpleNamespace(
            content=[SimpleNamespace(type="text", text=json.dumps(self.answer))],
            stop_reason=self.stop_reason,
            usage=usage,
        )


@pytest.fixture
def client():
    return TestClient(main.app)


def _use(monkeypatch, fake):
    monkeypatch.setattr(main, "get_create_message", lambda: fake)
    return fake


def test_returns_edits_for_the_resumes_sent(monkeypatch, client):
    fake = _use(monkeypatch, FakeModel(ANSWER))

    response = client.post("/resume-edit", json=REQUEST)

    assert response.status_code == 200, response.text
    body = response.json()
    # An id that wasn't sent is dropped.
    assert [resume["id"] for resume in body["resumes"]] == ["1", "2"]
    assert body["resumes"][0]["edits"] == [EDIT]
    assert body["resumes"][0]["changelog"] == ["Changed the email address"]
    assert body["note"] == "The second resume shows no email."
    # 1,000 input and 100 output tokens at Sonnet's prices.
    assert body["cost_usd"] == 0.003
    [call] = fake.calls
    assert call["model"] == "claude-sonnet-5-5"
    prompt = call["messages"][0]["content"]
    # Neither the resume nor the request can close its own tag.
    assert prompt.count("</resume>") == 2
    assert prompt.count("</request>") == 1
    assert "previous_attempt_rejected" not in prompt


def test_a_retry_carries_the_reasons(monkeypatch, client):
    fake = _use(monkeypatch, FakeModel(ANSWER))

    client.post("/resume-edit", json={**REQUEST, "feedback": ["Resume 1: it didn't compile"]})

    assert "- Resume 1: it didn't compile" in fake.calls[0]["messages"][0]["content"]


@pytest.mark.parametrize(
    ("answer", "stop_reason", "message"),
    [
        (ANSWER, "max_tokens", "no usable answer"),
        ({"resumes": [{"id": "1"}], "note": ""}, "end_turn", "couldn't be read"),
    ],
)
def test_an_unusable_answer_reports_what_it_cost(monkeypatch, client, answer, stop_reason, message):
    _use(monkeypatch, FakeModel(answer, stop_reason))

    response = client.post("/resume-edit", json=REQUEST)

    assert response.status_code == 502
    detail = response.json()["detail"]
    assert message in detail["message"]
    assert detail["spent"]["cost_usd"] == 0.003


@pytest.mark.parametrize("change", [{"instruction": ""}, {"resumes": []}])
def test_an_empty_request_is_refused(client, change):
    assert client.post("/resume-edit", json={**REQUEST, **change}).status_code == 422

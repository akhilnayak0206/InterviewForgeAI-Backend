import httpx
import pytest
from openai import RateLimitError

from tests.helpers import FakeProvider, events


@pytest.fixture
def reply_with(monkeypatch):
    def use(*tokens, error=None):
        provider = FakeProvider(*tokens, error=error)
        monkeypatch.setattr("app.services.ai.get_provider", lambda: provider)
        return provider

    return use


def test_a_reply_is_streamed_and_saved(person, reply_with):
    provider = reply_with("Hel", "lo")
    session_id = person.new_session("Databases")
    got = events(person.post(f"/sessions/{session_id}/chat/stream", json={"content": "Hi there"}))

    assert [e["type"] for e in got] == ["token", "token", "done"]
    assert "Databases" in provider.messages[0]["content"]
    saved = person.get(f"/sessions/{session_id}/messages/").json()["items"]
    assert sorted((m["role"], m["content"]) for m in saved) == [
        ("assistant", "Hello"),
        ("user", "Hi there"),
    ]


def test_the_ai_sees_the_earlier_messages(person, reply_with):
    session_id = person.new_session()
    reply_with("First answer")
    person.post(f"/sessions/{session_id}/chat/stream", json={"content": "One"})
    provider = reply_with("Second answer")
    person.post(f"/sessions/{session_id}/chat/stream", json={"content": "Two"})
    assert [m["content"] for m in provider.messages[1:]] == ["One", "First answer", "Two"]


def test_an_ai_error_becomes_a_clear_message(person, reply_with):
    response = httpx.Response(429, request=httpx.Request("POST", "http://ai"))
    reply_with(error=RateLimitError("secret detail", response=response, body=None))
    got = events(
        person.post(f"/sessions/{person.new_session()}/chat/stream", json={"content": "Hi"})
    )
    assert got[-1]["type"] == "error"
    assert "secret" not in got[-1]["detail"]

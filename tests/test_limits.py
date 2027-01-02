import pytest

from app.core.config import settings
from tests.test_interview import RESUME


@pytest.fixture
def one_ai_call(monkeypatch):
    monkeypatch.setattr(settings, "RATE_LIMIT_CHAT_MAX", 1)


def test_chat_and_interview_share_one_limit_per_user(person, other_person, one_ai_call):
    session_id = person.new_session()
    # An empty start is refused inside the stream, so no AI is needed here.
    assert person.post(f"/sessions/{session_id}/interview", json={}).status_code == 200

    for path, body in (
        ("interview", {"resume_text": RESUME}),
        ("chat/stream", {"content": "Hi"}),
        ("chat/", {"content": "Hi"}),
    ):
        refused = person.post(f"/sessions/{session_id}/{path}", json=body)
        assert refused.status_code == 429, path
        assert int(refused.headers["retry-after"]) > 0
        assert "Try again in" in refused.json()["detail"]
    assert person.get(f"/sessions/{session_id}/messages/").json()["items"] == []

    other_url = f"/sessions/{other_person.new_session()}/interview"
    assert other_person.post(other_url, json={}).status_code == 200


def test_reading_is_not_limited(person, one_ai_call):
    url = f"/sessions/{person.new_session()}/interview"
    assert [person.get(url).status_code for _ in range(5)] == [200] * 5


def test_login_signup_and_embedding_are_limited(app_client, person, monkeypatch):
    document = person.upload("FastAPI and PostgreSQL are needed.")
    monkeypatch.setattr(settings, "RATE_LIMIT_AUTH_MAX", 0)
    monkeypatch.setattr(settings, "RATE_LIMIT_EMBED_MAX", 0)
    login = {"username": person.email, "password": person.password}
    signup = {"email": "new@example.com", "password": "long-enough"}
    assert app_client.post("/api/v1/auth/login", data=login).status_code == 429
    assert app_client.post("/api/v1/auth/signup", json=signup).status_code == 429
    assert person.post(f"/documents/{document['id']}/embed").status_code == 429


def test_without_redis_requests_still_work(person, one_ai_call, monkeypatch):
    monkeypatch.setattr("app.redis.deps.get_redis_client", lambda: None)
    url = f"/sessions/{person.new_session()}/interview"
    assert [person.post(url, json={}).status_code for _ in range(3)] == [200] * 3


def test_very_long_texts_are_refused(person):
    url = f"/sessions/{person.new_session()}/interview"
    assert person.post(url, json={"resume_text": "x" * 50_001}).status_code == 422
    assert person.post(url, json={"answer": "x" * 50_001}).status_code == 422

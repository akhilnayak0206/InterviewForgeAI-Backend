"""Shared test setup: a throwaway database, a signed-in user, and no real AI.

Settings are read when the app is imported, so the environment is set first.
"""

import hashlib
import math
import os
import re
import tempfile
import uuid

DATABASE_URL = os.environ.get(
    "TEST_DATABASE_URL", "postgresql+psycopg://forgeai:forgeai@localhost:5544/test"
)
if not DATABASE_URL.rsplit("/", 1)[-1].startswith("test"):
    raise RuntimeError("TEST_DATABASE_URL must name a database that starts with 'test'")

os.environ.update(
    DATABASE_URL=DATABASE_URL,
    REDIS_HOST=os.environ.get("TEST_REDIS_HOST", "localhost"),
    REDIS_PORT=os.environ.get("TEST_REDIS_PORT", "6391"),
    JWT_SECRET_KEY="only-for-tests-" + "x" * 32,
    LLM_PROVIDER="openai",
    OPENAI_API_KEY="test",
    OPENAI_FALLBACK_MODEL="",
    OPENROUTER_API_KEY="test",
    OPENROUTER_BASE_URL="http://127.0.0.1:9",  # nothing listens here
    UPLOAD_DIR=tempfile.mkdtemp(prefix="forgeai-test-"),
    RATE_LIMIT_AUTH_MAX="100000",
)

import pytest  # noqa: E402
from alembic.config import Config  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from alembic import command  # noqa: E402
from app.documents.embedding_service import EmbeddingResult  # noqa: E402

API = "/api/v1"


def word_vector(text: str) -> list[float]:
    """A stand-in for the embedding model: texts that share words get similar vectors."""
    vector = [0.0] * 1024
    for word in re.findall(r"[a-z0-9+#]+", text.lower()):
        vector[int(hashlib.md5(word.encode()).hexdigest(), 16) % 1024] += 1.0
    length = math.sqrt(sum(v * v for v in vector)) or 1.0
    return [v / length for v in vector]


def fake_embed_texts(texts, **_):
    return EmbeddingResult(
        embeddings=[word_vector(t) for t in texts], model="fake", total_tokens=len(texts)
    )


@pytest.fixture(scope="session", autouse=True)
def database():
    command.upgrade(Config("alembic.ini"), "head")


@pytest.fixture(autouse=True)
def no_real_ai(monkeypatch):
    monkeypatch.setattr("app.documents.embedding_pipeline.embed_texts", fake_embed_texts)
    monkeypatch.setattr("app.rag.retriever.embed_texts", fake_embed_texts)


@pytest.fixture(scope="session")
def app_client():
    from app.main import app

    with TestClient(app, raise_server_exceptions=False) as client:
        yield client


class Person:
    """A signed-up user with helpers for the calls most tests need."""

    def __init__(self, client: TestClient):
        self.http = client
        self.email = f"t{uuid.uuid4().hex[:12]}@example.com"
        self.password = "a-test-password"
        created = client.post(
            f"{API}/auth/signup", json={"email": self.email, "password": self.password}
        )
        assert created.status_code == 201, created.text
        self.id = uuid.UUID(created.json()["id"])
        login = client.post(
            f"{API}/auth/login", data={"username": self.email, "password": self.password}
        )
        self.headers = {"Authorization": f"Bearer {login.json()['access_token']}"}

    def request(self, method: str, path: str, **kwargs):
        return self.http.request(method, API + path, headers=self.headers, **kwargs)

    def get(self, path, **kwargs):
        return self.request("GET", path, **kwargs)

    def post(self, path, **kwargs):
        return self.request("POST", path, **kwargs)

    def new_session(self, title="Python") -> str:
        response = self.post("/sessions/", json={"title": title})
        assert response.status_code == 201, response.text
        return response.json()["id"]

    def upload(self, text: str, *, session_id=None, kind="job_description") -> dict:
        params = {"document_type": kind} | ({"session_id": session_id} if session_id else {})
        response = self.post(
            "/documents/upload",
            params=params,
            files={"file": ("notes.txt", text.encode(), "text/plain")},
        )
        assert response.status_code == 201, response.text
        return response.json()


@pytest.fixture
def person(app_client):
    return Person(app_client)


@pytest.fixture
def other_person(app_client):
    return Person(app_client)

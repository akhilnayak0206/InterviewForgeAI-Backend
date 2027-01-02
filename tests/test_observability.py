import asyncio
import logging
import time
import uuid
from types import SimpleNamespace

import pytest
from langchain_core.language_models.fake_chat_models import GenericFakeChatModel
from langchain_core.messages import AIMessage
from langgraph.graph import START, StateGraph

from app.core.config import settings
from app.core.providers import OpenAIProvider
from app.observability.ai_usage import (
    AIUsageRecorder,
    estimated_cost,
    record_ai_call,
    set_ai_usage_owner,
)
from app.observability.logs import request_id
from tests.helpers import events


class CountingModel(GenericFakeChatModel):
    def _get_ls_params(self, **_):
        return {"ls_model_name": "openai/gpt-oss-120b"}


def test_each_step_of_a_workflow_is_counted(person, other_person):
    session_id = person.new_session()
    tokens = {"input_tokens": 100, "output_tokens": 20, "total_tokens": 120}
    model = CountingModel(messages=iter([AIMessage("Hi", usage_metadata=tokens)] * 2))

    async def step(state: dict):
        await model.ainvoke("Hello")
        return {}

    workflow = StateGraph(dict)
    workflow.add_node("generate_question", step)
    workflow.add_node("generate_report", step)
    workflow.add_edge(START, "generate_question")
    workflow.add_edge("generate_question", "generate_report")

    async def run():
        set_ai_usage_owner(person.id, uuid.UUID(session_id))
        await workflow.compile().ainvoke({}, config={"callbacks": [AIUsageRecorder()]})

    asyncio.run(run())
    usage = person.get("/usage", params={"session_id": session_id}).json()
    assert (usage["calls"], usage["failed_calls"], usage["input_tokens"]) == (2, 0, 200)
    assert set(usage["by_purpose"]) == {"generate_question", "generate_report"}
    assert usage["estimated_cost_usd"] == pytest.approx(2 * (100 * 0.15 + 20 * 0.60) / 1_000_000)
    assert other_person.get("/usage").json()["calls"] == 0


def test_a_chat_stream_is_counted_also_when_it_fails(person, monkeypatch):
    def chunk(content=None, usage=None):
        choices = [SimpleNamespace(delta=SimpleNamespace(content=content))] if content else []
        return SimpleNamespace(choices=choices, usage=usage)

    async def stream(fail):
        yield chunk("Hel")
        if fail:
            raise RuntimeError("private text")
        yield chunk("lo")
        yield chunk(usage=SimpleNamespace(prompt_tokens=7, completion_tokens=2))

    def provider_with(fail):
        async def create(**kwargs):
            assert kwargs["stream_options"] == {"include_usage": True}
            return stream(fail)

        client = SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=create)))
        monkeypatch.setattr("app.core.providers.async_openai_client", client)

    monkeypatch.setattr("app.services.ai.get_provider", OpenAIProvider)
    monkeypatch.setattr(settings, "OPENAI_FALLBACK_MODEL", None)
    url = f"/sessions/{person.new_session()}/chat/stream"
    provider_with(fail=False)
    assert events(person.post(url, json={"content": "Hi"}))[-1]["type"] == "done"
    provider_with(fail=True)
    assert events(person.post(url, json={"content": "Hi"}))[-1]["type"] == "error"

    chat = person.get("/usage").json()["by_purpose"]["chat"]
    assert (chat["calls"], chat["failed_calls"]) == (2, 1)
    assert (chat["input_tokens"], chat["output_tokens"]) == (7, 2)


def test_a_model_without_a_price_has_no_cost():
    assert estimated_cost("something-new", 1000, 1000) is None


def test_recording_never_breaks_the_feature(monkeypatch):
    def broken():
        raise RuntimeError("database down")

    monkeypatch.setattr("app.observability.ai_usage.SessionLocal", broken)
    record_ai_call(purpose="chat", model="m", started=time.perf_counter())


def test_log_lines_and_answers_share_the_request_id(app_client, person, capfd):
    from app.observability.logs import configure_logging

    configure_logging()  # write to the captured output
    given = f"test-{uuid.uuid4().hex}"
    response = app_client.get("/api/v1/auth/me", headers=person.headers | {"X-Request-ID": given})
    assert response.headers["x-request-id"] == given
    assert f"{given} | app.observability.requests | GET /api/v1/auth/me" in capfd.readouterr().err

    unsafe = app_client.get("/", headers={"X-Request-ID": "x y; fake log line"})
    assert unsafe.headers["x-request-id"] != "x y; fake log line"


def test_the_id_also_reaches_threads():
    async def main():
        request_id.set("abc")
        set_ai_usage_owner(None, None)
        return await asyncio.to_thread(request_id.get)

    assert asyncio.run(main()) == "abc"
    assert logging.getLogger("app").level == logging.INFO


def test_ready_and_metrics(app_client, monkeypatch):
    assert app_client.get("/ready").json() == {"ready": True, "database": True, "interviews": True}
    monkeypatch.setattr("app.core.graph._checkpointer", None)
    assert app_client.get("/ready").status_code == 503

    assert app_client.get("/metrics").status_code == 404
    monkeypatch.setattr(settings, "METRICS_TOKEN", "a-token")
    assert app_client.get("/metrics").status_code == 404
    page = app_client.get("/metrics", headers={"Authorization": "Bearer a-token"})
    assert "http_request_seconds_count" in page.text

import asyncio
import time

import pytest
from langchain_core.messages import AIMessage

from app.core.config import settings
from app.workflows import llm as workflow_llm
from app.workflows.contracts import CandidateProfile, Evaluation
from app.workflows.interview_nodes import determine_difficulty, next_difficulty
from tests.helpers import events

RESUME = "Backend engineer. Five years of Python, FastAPI and PostgreSQL at a payments company."


def marks(value: int, **other) -> Evaluation:
    parts = ("accuracy", "depth", "completeness", "relevance", "communication")
    return Evaluation(**dict.fromkeys(parts, value) | other, reasoning="Because.")


class FakeLLM:
    """Answers each interview prompt with a fixed reply; can fail on request."""

    def __init__(self):
        self.prompts: list[str] = []
        self.fail_on: str | None = None
        self.evaluation: object = marks(80)
        self.seconds = 0.0

    async def ainvoke(self, prompt: str):
        self.prompts.append(prompt)
        await asyncio.sleep(self.seconds)
        replies = {
            "Extract the top 5": AIMessage("FastAPI, Redis"),
            "preparing an interview": CandidateProfile(
                summary="Backend", years_of_experience=6, skills=["Python", "FastAPI"]
            ),
            "Generate ONE focused": AIMessage(f"Question {len(self.prompts)}?"),
            "evaluating a candidate's answer": self.evaluation,
            "interview coach.": AIMessage("Well done."),
            "comprehensive interview report": AIMessage("# Report"),
        }
        for marker, reply in replies.items():
            if marker in prompt:
                if marker == self.fail_on:
                    raise RuntimeError("the AI is unavailable: secret detail")
                return reply
        raise AssertionError(f"unexpected prompt: {prompt[:80]}")


@pytest.fixture
def llm(monkeypatch):
    fake = FakeLLM()
    monkeypatch.setattr("app.workflows.llm.get_workflow_llm", lambda **_: fake)
    return fake


def test_a_whole_interview(person, llm):
    url = f"/sessions/{person.new_session()}/interview"
    assert person.get(url).json()["status"] == "not_started"

    first = events(person.post(url, json={"resume_text": RESUME, "max_questions": 2}))[-1]
    assert (first["type"], first["question_number"], first["is_complete"]) == ("done", 1, False)

    second = events(person.post(url, json={"answer": "I would add an index."}))[-1]
    assert (second["question_number"], second["previous_score"]) == (2, 80)
    assert second["current_question"] != first["current_question"]

    last = events(person.post(url, json={"answer": "I would measure first."}))[-1]
    assert last["is_complete"] and last["average_score"] == 80
    assert last["final_report"] == "# Report"
    assert person.get(url).json()["status"] == "completed"

    after = events(person.post(url, json={"answer": "More?"}))
    assert after[-1]["type"] == "error"


def test_a_failed_turn_continues_without_storing_the_answer_twice(person, llm):
    session_id = person.new_session()
    url = f"/sessions/{session_id}/interview"
    person.post(url, json={"resume_text": RESUME, "max_questions": 1})

    llm.fail_on = "comprehensive interview report"
    failed = events(person.post(url, json={"answer": "My only answer"}))[-1]
    assert failed["type"] == "error" and "secret" not in failed["detail"]
    assert person.get(url).json()["status"] == "interrupted"

    llm.fail_on = None
    assert events(person.post(url, json={"answer": "ignored"}))[-1]["is_complete"]
    messages = person.get(f"/sessions/{session_id}/messages/").json()["items"]
    answers = [m["content"] for m in messages if m["role"] == "user"]
    assert sorted(answers) == sorted([RESUME, "My only answer"])


def test_starting_needs_a_resume(person, llm):
    url = f"/sessions/{person.new_session()}/interview"
    assert events(person.post(url, json={}))[-1]["type"] == "error"
    assert person.post(url, json={"resume_text": "short"}).status_code == 422


def test_feedback_and_the_next_question_are_written_at_the_same_time(person, llm):
    url = f"/sessions/{person.new_session()}/interview"
    person.post(url, json={"resume_text": RESUME, "max_questions": 2})
    llm.seconds, started = 0.5, time.perf_counter()
    got = events(person.post(url, json={"answer": "An index."}))
    assert got[-1]["question_number"] == 2 and got[-1]["previous_feedback"] == "Well done."
    assert time.perf_counter() - started < 1.4  # three calls, but only two in a row


def test_when_one_of_two_steps_fails_the_other_is_not_repeated(person, llm):
    url = f"/sessions/{person.new_session()}/interview"
    person.post(url, json={"resume_text": RESUME, "max_questions": 2})
    llm.fail_on = "interview coach."
    assert events(person.post(url, json={"answer": "An index."}))[-1]["type"] == "error"
    llm.fail_on = None
    done = events(person.post(url, json={"answer": "ignored"}))[-1]
    assert (done["question_number"], done["previous_feedback"]) == (2, "Well done.")
    last = events(person.post(url, json={"answer": "Measure."}))[-1]
    assert last["is_complete"]


@pytest.mark.parametrize("bad", [None, AIMessage("Score: 90")])
def test_an_unusable_score_is_an_error_and_never_a_guess(person, llm, bad):
    url = f"/sessions/{person.new_session()}/interview"
    person.post(url, json={"resume_text": RESUME, "max_questions": 1})
    llm.evaluation = bad
    before = len(llm.prompts)
    assert events(person.post(url, json={"answer": "An index."}))[-1]["type"] == "error"
    assert len(llm.prompts) == before + 2  # asked once more, then stopped

    llm.evaluation = marks(60)
    assert events(person.post(url, json={"answer": "ignored"}))[-1]["average_score"] == 60


def test_the_score_is_calculated_from_the_marks():
    assert marks(100).score == 100 and marks(0).score == 0
    assert marks(50, accuracy=100).score == 68
    with pytest.raises(ValueError):
        marks(101)


def test_the_level_follows_experience_and_then_the_scores():
    levels = [determine_difficulty({"years_of_experience": y})["difficulty"] for y in (0, 3, 9)]
    assert levels == ["junior", "mid", "senior"]
    assert next_difficulty("mid", 90) == "senior" and next_difficulty("mid", 20) == "junior"
    assert next_difficulty("mid", 60) == "mid" and next_difficulty("senior", 100) == "senior"


def test_which_model_does_what(monkeypatch):
    for name, value in (
        ("OPENAI_MODEL", "big"),
        ("OPENAI_FALLBACK_MODEL", "small"),
        ("OPENAI_SIMPLE_MODEL", None),
    ):
        monkeypatch.setattr(settings, name, value)
    assert workflow_llm._model_names(simple=True) == ["big", "small"]
    monkeypatch.setattr(settings, "OPENAI_SIMPLE_MODEL", "small")
    assert workflow_llm._model_names(simple=True) == ["small", "big"]
    assert workflow_llm._model_names(simple=False) == ["big", "small"]


def test_a_refused_request_goes_to_the_other_model(monkeypatch):
    """Through real HTTP, so this also covers how the shape is sent and read."""
    import json
    import threading
    from http.server import BaseHTTPRequestHandler, HTTPServer

    asked = []

    class Provider(BaseHTTPRequestHandler):
        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers["content-length"])))
            asked.append((body["model"], body.get("response_format", {}).get("type")))
            ok = body["model"] == "small"
            reply = {"id": "1", "object": "chat.completion", "created": 1, "model": "small"}
            content = marks(70).model_dump_json() if body.get("response_format") else "Hello"
            reply["choices"] = [
                {
                    "index": 0,
                    "finish_reason": "stop",
                    "message": {"role": "assistant", "content": content},
                }
            ]
            self.send_response(200 if ok else 429)
            self.send_header("content-type", "application/json")
            self.end_headers()
            self.wfile.write(json.dumps(reply if ok else {"error": {"message": "limit"}}).encode())

        def log_message(self, *_):
            pass

    server = HTTPServer(("127.0.0.1", 0), Provider)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    real = workflow_llm.ChatOpenAI
    url = f"http://127.0.0.1:{server.server_port}"
    monkeypatch.setattr(workflow_llm, "ChatOpenAI", lambda **o: real(**o | {"base_url": url}))
    monkeypatch.setattr(settings, "OPENAI_MODEL", "big")
    monkeypatch.setattr(settings, "OPENAI_FALLBACK_MODEL", "small")
    workflow_llm.get_workflow_llm.cache_clear()
    try:
        assert asyncio.run(workflow_llm.ask_for(Evaluation, "Grade")).score == 70
        assert asyncio.run(workflow_llm.ask("Say hello")) == "Hello"
    finally:
        workflow_llm.get_workflow_llm.cache_clear()
        server.shutdown()
    assert asked == [
        ("big", "json_schema"),
        ("small", "json_schema"),
        ("big", None),
        ("small", None),
    ]

from types import SimpleNamespace

import pytest

from tests.helpers import events

RESUME = "Backend engineer. Five years of Python, FastAPI and PostgreSQL at a payments company."


class FakeLLM:
    """Answers each interview prompt with a fixed reply; can fail on request."""

    def __init__(self):
        self.prompts: list[str] = []
        self.fail_on: str | None = None

    async def ainvoke(self, prompt: str):
        self.prompts.append(prompt)
        replies = {
            "analyzing a candidate's resume": "- Backend, 5 years",
            "skill extraction specialist": "Python, FastAPI",
            "calibrating interview difficulty": "senior",
            "Generate ONE focused": f"Question {len(self.prompts)}?",
            "evaluating a candidate's answer": "Score: 80\n\nGood answer.",
            "interview coach.": "Well done.",
            "comprehensive interview report": "# Report",
        }
        for marker, reply in replies.items():
            if marker in prompt:
                if marker == self.fail_on:
                    raise RuntimeError("the AI is unavailable")
                return SimpleNamespace(content=reply)
        raise AssertionError(f"unexpected prompt: {prompt[:80]}")


@pytest.fixture
def llm(monkeypatch):
    fake = FakeLLM()
    monkeypatch.setattr("app.workflows.interview_nodes.get_workflow_llm", lambda: fake)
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
    assert events(person.post(url, json={"answer": "My only answer"}))[-1]["type"] == "error"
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

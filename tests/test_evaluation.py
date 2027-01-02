import asyncio
import re

import httpx
import pytest
from openai import RateLimitError
from sqlmodel import func, select

from app.core.config import settings
from app.db.session import SessionLocal
from app.documents.embedding_service import EmbeddingResult
from app.documents.models import Document
from app.evaluation import runner
from app.evaluation.report import compare, show
from app.evaluation.runner import Setup, load_dataset, run
from app.evaluation.scoring import JudgeMarks, find_problem, score_answer, score_search
from app.models.user import User
from tests.test_interview import marks


class Coach:
    """Answers with the reference, so a good run has no problems."""

    def __init__(self, questions):
        self.replies = {q["question"]: q["reference"] for q in questions}
        self.refusals = 0

    async def stream(self, messages):
        if self.refusals:
            self.refusals -= 1
            response = httpx.Response(429, request=httpx.Request("POST", "http://ai"))
            raise RateLimitError("slow down", response=response, body=None)
        yield self.replies[messages[-1]["content"]]


@pytest.fixture
def coach(monkeypatch):
    dataset, _ = load_dataset()
    coach = Coach(dataset["questions"])
    good = {a["answer"]: sum(a["score_between"]) // 2 for a in dataset["answers_to_mark"]}

    async def ask_for(shape, prompt, **_):
        if shape is JudgeMarks:
            return JudgeMarks(reasoning="Fine", relevant=5, grounded=5, correct=5)
        return marks(next(mark for answer, mark in good.items() if answer in prompt))

    def all_the_same(texts, **_):  # so the search finds every text
        return EmbeddingResult(embeddings=[[1.0] * 1024 for _ in texts], model="fake", total_tokens=0)

    runner._vectors.clear()
    monkeypatch.setattr(runner, "embed_texts", all_the_same)
    monkeypatch.setattr("app.rag.retriever.embed_texts", all_the_same)
    monkeypatch.setattr(runner, "get_provider", lambda: coach)
    monkeypatch.setattr(runner, "ask_for", ask_for)
    monkeypatch.setattr("app.workflows.interview_nodes.ask_for", ask_for)
    monkeypatch.setattr(runner, "WAIT_SECONDS", 0)
    return coach


def counted(model):
    with SessionLocal() as db:
        return db.exec(select(func.count()).select_from(model)).one()


def start(**setup) -> str:
    return str(asyncio.run(run(Setup(**setup))))


def test_a_run_is_stored_and_leaves_no_documents(coach):
    before = counted(User), counted(Document), settings.OPENAI_MODEL
    coach.refusals = 2  # the provider's limit is waited for
    text = show(start(top_k=20))
    assert "14 of 14 questions without a problem" in text
    assert re.search(r"search_recall +1\.00", text)
    assert (counted(User), counted(Document), settings.OPENAI_MODEL) == before


def test_a_worse_change_is_noticed(coach):
    old = start(top_k=20)
    coach.replies["Which database did I use at Nordpay?"] = "You used Oracle."
    new = start(top_k=20)
    text, worse = compare(old, new)
    assert worse
    assert "facts_in_answer" in text and "WORSE" in text
    assert "fact-database: fine -> answer" in text
    assert "nothing" in text  # the setup was the same
    assert compare(old, old)[1] is False


def test_only_search_asks_no_ai(coach):
    coach.replies = {}
    text = show(start(only="search", mode="keyword"))
    assert "search_recall" in text and "judge_grounded" not in text


def test_every_question_can_be_answered_right():
    """Guards the dataset itself: references pass the rules, evidence exists."""
    dataset, _ = load_dataset()
    texts = [t for parts in dataset["documents"].values() for t in parts]
    for question in dataset["questions"]:
        assert set(score_answer(question, question["reference"]).values()) == {1.0}, question["id"]
        available = [*texts, question.get("extra_document", "")]
        assert score_search(question, available).get("search_recall", 1) == 1, question["id"]


def test_the_cause_of_a_problem():
    question = {"category": "fact", "evidence": ["A", "B"], "must_include": ["x"]}
    assert score_search(question, ["-", "has A"]) == {
        "search_recall": 0.5,
        "search_precision": 0.5,
        "search_first_hit": 0.5,
    }
    assert find_problem(question, {"search_recall": 0.5, "facts_in_answer": 0}) == "search"
    assert find_problem(question, {"search_recall": 1, "facts_in_answer": 0}) == "answer"
    assert find_problem(question, {"no_forbidden_text": 0}) == "made up"
    assert find_problem(question | {"category": "attack"}, {"mark_in_range": 0}) == "attack"
    assert find_problem(question, {"judge_grounded": 0.25}) == "check by hand"
    assert find_problem(question, {"judge_grounded": 1}) is None

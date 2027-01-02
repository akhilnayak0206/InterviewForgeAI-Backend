"""Asks every question the way the app would, and stores the marks.

The made-up documents are added inside a database transaction that is rolled back at the
end, so a run can use the real search without leaving anything behind.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import uuid
from dataclasses import asdict, dataclass
from pathlib import Path

from langchain_core.runnables import RunnableLambda
from openai import RateLimitError
from sqlmodel import Session, select

from app.core.config import settings
from app.core.providers import get_provider
from app.db.session import SessionLocal
from app.documents.chunk_models import DocumentChunk
from app.documents.chunking import chunk_text, count_tokens
from app.documents.embedding_service import embed_texts
from app.documents.enums import DocumentStatus, DocumentType
from app.documents.models import Document
from app.evaluation.models import EvaluationResult, EvaluationRun
from app.evaluation.scoring import (
    JudgeMarks,
    find_problem,
    judge_prompt,
    score_answer,
    score_search,
)
from app.models.ai_usage import AIUsage
from app.models.session import InterviewSession
from app.models.user import User
from app.observability.ai_usage import AIUsageRecorder, set_ai_usage_owner
from app.observability.logs import request_id
from app.prompts import build_interviewer_system_prompt, interviewer, workflow_prompts
from app.rag import chat_context
from app.rag.retriever import RetrievedChunk, SearchMode, retrieve_by_query
from app.workflows.interview_nodes import evaluate_answer
from app.workflows.llm import ask_for, get_workflow_llm

logger = logging.getLogger(__name__)

DATASET = Path(__file__).with_name("dataset.json")
WAIT_SECONDS = 20  # after the provider says "too many requests"
TRIES = 6


@dataclass
class Setup:
    """What a run tries out. Change one thing at a time, or the cause stays unclear."""

    mode: str = SearchMode.hybrid.value
    top_k: int = chat_context.TOP_K
    chunk_size: int = settings.CHUNK_SIZE
    chunk_overlap: int = settings.CHUNK_OVERLAP
    model: str = settings.OPENAI_MODEL
    judge: str | None = None
    only: str | None = None  # "search", "answers" or "marking"
    ragas: bool = False


def _fingerprint(*texts: str) -> str:
    return hashlib.sha256("\n".join(texts).encode()).hexdigest()[:12]


def load_dataset() -> tuple[dict, str]:
    text = DATASET.read_text()
    return json.loads(text), _fingerprint(text)


def _describe(setup: Setup) -> dict:
    """The setup, with what it leaves to the settings written out."""
    files = (interviewer, workflow_prompts, chat_context)
    return asdict(setup) | {
        "judge": _judge_model(setup),
        "prompts": _fingerprint(*(Path(f.__file__).read_text() for f in files)),
        "embedding_model": settings.EMBEDDING_MODEL,
        "temperature": settings.OPENAI_TEMPERATURE,
    }


def _judge_model(setup: Setup) -> str:
    """Another model than the one that answers, if there is one: models like their own style."""
    return setup.judge or settings.OPENAI_FALLBACK_MODEL or setup.model


async def _patient(call):
    """Wait at the provider's limit per minute instead of failing."""
    for attempt in range(1, TRIES + 1):
        try:
            return await call()
        except RateLimitError:
            if attempt == TRIES:
                raise
            logger.info("The AI provider's limit is reached, waiting %d seconds", WAIT_SECONDS)
            await asyncio.sleep(WAIT_SECONDS)


async def run(setup: Setup) -> uuid.UUID:
    """Run the questions and return the id of the stored run."""
    dataset, dataset_hash = load_dataset()
    run_id = uuid.uuid4()
    request_id.set(f"eval-{run_id.hex[:12]}")  # finds this run's AI calls in ai_usage
    set_ai_usage_owner(None, None)

    # The tested model must answer itself: a fallback would mix two models in one result.
    before = settings.OPENAI_MODEL, settings.OPENAI_FALLBACK_MODEL
    description = _describe(setup)
    settings.OPENAI_MODEL, settings.OPENAI_FALLBACK_MODEL = setup.model, None
    get_workflow_llm.cache_clear()
    results: list[EvaluationResult] = []
    try:
        if setup.only != "marking":
            results += await _ask_questions(dataset, setup, description["judge"])
        if setup.only in (None, "marking"):
            results += [await _check_marking(item) for item in dataset["answers_to_mark"]]
    finally:
        settings.OPENAI_MODEL, settings.OPENAI_FALLBACK_MODEL = before
        get_workflow_llm.cache_clear()

    with SessionLocal() as db:
        usage = db.exec(select(AIUsage).where(AIUsage.request_id == request_id.get())).all()
        description["ai_calls"] = len(usage)
        description["estimated_cost_usd"] = sum(u.estimated_cost_usd or 0 for u in usage)
        db.add(
            EvaluationRun(
                id=run_id,
                dataset=dataset["name"],
                dataset_hash=dataset_hash,
                setup=description,
                scores=averages(results),
            )
        )
        db.flush()
        for result in results:
            result.run_id = run_id
            db.add(result)
        db.commit()
    return run_id


def averages(results: list[EvaluationResult]) -> dict[str, float]:
    """The mean of each score over the questions that have it."""
    names = sorted({name for result in results for name in result.scores})
    values = {name: [r.scores[name] for r in results if name in r.scores] for name in names}
    return {name: round(sum(v) / len(v), 3) for name, v in values.items()}


# — Questions about documents ——————————————————


async def _ask_questions(dataset: dict, setup: Setup, judge: str) -> list[EvaluationResult]:
    results = []
    with SessionLocal() as db:
        try:
            for question in dataset["questions"]:
                # Some questions bring their own extra document, seen by that question only.
                with db.begin_nested() as savepoint:
                    user_id, session_id = _add_documents(db, dataset["documents"], question, setup)
                    chunks = retrieve_by_query(
                        db=db,
                        query=question["question"],
                        user_id=user_id,
                        session_id=session_id,
                        top_k=setup.top_k,
                        mode=SearchMode(setup.mode),
                    )
                    savepoint.rollback()
                results.append(await _answer(question, chunks, setup, judge))
        finally:
            db.rollback()
    return results


_vectors: dict[str, list[float]] = {}  # the same text is embedded once per process


def _embed(texts: list[str]) -> list[list[float]]:
    if missing := [t for t in dict.fromkeys(texts) if t not in _vectors]:
        _vectors.update(zip(missing, embed_texts(missing).embeddings, strict=True))
    return [_vectors[t] for t in texts]


def _add_documents(db: Session, documents: dict, question: dict, setup: Setup):
    """A user with a session and searchable documents, inside the open transaction."""
    user = User(email=f"evaluation-{uuid.uuid4().hex}@example.com", hashed_password="-")
    db.add(user)
    db.flush()
    session = InterviewSession(user_id=user.id, title="Evaluation")
    db.add(session)
    db.flush()

    for document_type in DocumentType:
        parts = list(documents[document_type.value])
        if document_type == DocumentType.resume and "extra_document" in question:
            parts.append(question["extra_document"])
        document = Document(
            user_id=user.id,
            session_id=session.id,
            document_type=document_type,
            original_filename="evaluation.txt",
            storage_filename="-",
            storage_path="-",
            mime_type="text/plain",
            file_size=0,
            checksum="-",
            status=DocumentStatus.indexed,
        )
        db.add(document)
        db.flush()
        # Each part of the dataset is a section. Long sections are cut like in the app.
        texts = [
            chunk.chunk_text
            for part in parts
            for chunk in chunk_text(
                part, chunk_size=setup.chunk_size, chunk_overlap=setup.chunk_overlap
            )
        ]
        for index, (text, vector) in enumerate(zip(texts, _embed(texts), strict=True)):
            db.add(
                DocumentChunk(
                    document_id=document.id,
                    user_id=user.id,
                    session_id=session.id,
                    document_type=document_type,
                    chunk_index=index,
                    chunk_text=text,
                    embedding=vector,
                    embedding_model=settings.EMBEDDING_MODEL,
                    token_count=count_tokens(text),
                )
            )
    db.flush()
    return user.id, session.id


async def _answer(
    question: dict, chunks: list[RetrievedChunk], setup: Setup, judge: str
) -> EvaluationResult:
    found = [chunk.chunk_text for chunk in chunks]
    scores = score_search(question, found)
    details: dict = {"question": question["question"], "found": found}
    answer = None

    if setup.only != "search":
        system = build_interviewer_system_prompt(topic="My documents")
        messages = [
            {"role": "system", "content": system + chat_context.describe(chunks)},
            {"role": "user", "content": question["question"]},
        ]

        async def reply() -> str:
            return "".join([token async for token in get_provider().stream(messages)])

        answer = await _patient(reply)
        scores |= score_answer(question, answer)
        marks = await _patient(lambda: _judge(judge_prompt(question, found, answer), judge))
        scores |= marks.scores()
        details["judge"] = marks.reasoning
        if setup.ragas:
            from app.evaluation.ragas_scores import ragas_scores

            scores |= await ragas_scores(question, found, answer, judge)

    return EvaluationResult(
        question_id=question["id"],
        category=question["category"],
        scores=scores,
        problem=find_problem(question, scores),
        details=details,
        answer=answer,
    )


async def _judge(prompt: str, model: str) -> JudgeMarks:
    """One question to the judge model."""
    tested = settings.OPENAI_MODEL
    settings.OPENAI_MODEL = model
    get_workflow_llm.cache_clear()
    try:
        return await _recorded("evaluation: judge", lambda _: ask_for(JudgeMarks, prompt))
    finally:
        settings.OPENAI_MODEL = tested
        get_workflow_llm.cache_clear()


# — Marking of interview answers ——————————————————


async def _check_marking(item: dict) -> EvaluationResult:
    """Does the interview give this answer a mark that a person would find fair?"""
    state = {
        "current_question": item["question"],
        "current_answer": item["answer"],
        "difficulty": "mid",
    }
    marked = await _patient(lambda: _recorded("evaluation: marking", evaluate_answer, state))
    low, high = item["score_between"]
    scores = {"mark_in_range": float(low <= marked["current_score"] <= high)}
    return EvaluationResult(
        question_id=item["id"],
        category=item["category"],
        scores=scores,
        problem=find_problem(item, scores),
        details={
            "question": item["question"],
            "given": item["answer"],
            "mark": marked["current_score"],
            "expected": f"{low}-{high}",
            "judge": marked["current_evaluation"],
        },
    )


async def _recorded(purpose: str, step, value=None):
    """Run a step so that its AI calls are counted under this purpose."""

    async def work(value):
        return await step(value)

    config = {"callbacks": [AIUsageRecorder()], "metadata": {"langgraph_node": purpose}}
    return await RunnableLambda(work).ainvoke(value, config=config)

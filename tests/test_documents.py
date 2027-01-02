import asyncio
import uuid

import pytest

from app.db.session import SessionLocal
from app.documents.enums import DocumentType
from app.jobs.tasks import execute_job
from app.rag.retriever import retrieve_by_document_type, retrieve_by_query

TEXT = "We need a backend engineer with FastAPI, PostgreSQL and Redis experience."


@pytest.fixture
def queued(monkeypatch):
    """Collects queued jobs instead of sending them to a worker."""
    jobs = []

    async def enqueue(*, job_id, **_):
        jobs.append(str(job_id))
        return "queued"

    monkeypatch.setattr("app.documents.router.enqueue_job", enqueue)
    monkeypatch.setattr("app.jobs.queue.enqueue_job", enqueue)
    return jobs


def prepare(person, queued, text=TEXT, **kwargs) -> dict:
    document = person.upload(text, **kwargs)
    assert person.post(f"/documents/{document['id']}/embed").status_code == 202
    asyncio.run(execute_job({}, queued[-1]))
    return document


def test_a_document_is_prepared_by_a_job(person, queued):
    document = prepare(person, queued)
    assert person.get(f"/documents/{document['id']}").json()["status"] == "indexed"
    job = person.get(f"/jobs/{queued[-1]}").json()
    assert (job["status"], job["progress"]) == ("completed", 100)


def test_a_failed_job_is_tried_again_and_then_given_up(person, queued, monkeypatch):
    def broken(*_, **__):
        raise RuntimeError("no connection")

    monkeypatch.setattr("app.documents.embedding_pipeline.embed_texts", broken)
    document = prepare(person, queued)
    asyncio.run(execute_job({}, queued[0]))
    asyncio.run(execute_job({}, queued[0]))
    job = person.get(f"/jobs/{queued[0]}").json()
    assert job["status"] == "dead"
    assert len(queued) == 3  # the first try and two more
    assert person.get(f"/documents/{document['id']}").json()["status"] == "failed"


def test_the_same_file_twice_is_refused(person):
    person.upload(TEXT)
    again = person.post(
        "/documents/upload",
        params={"document_type": "job_description"},
        files={"file": ("again.txt", TEXT.encode(), "text/plain")},
    )
    assert again.status_code == 409


def test_a_file_that_is_not_a_pdf_is_refused(person):
    response = person.post(
        "/documents/upload",
        params={"document_type": "resume"},
        files={"file": ("cv.pdf", b"not a pdf", "application/pdf")},
    )
    assert 400 <= response.status_code < 500


def test_documents_and_jobs_are_private(person, other_person, queued):
    document = prepare(person, queued)
    assert other_person.get(f"/documents/{document['id']}").status_code in (403, 404)
    assert other_person.post(f"/documents/{document['id']}/embed").status_code in (403, 404)
    assert other_person.get(f"/jobs/{queued[-1]}").status_code == 404


def test_search_never_returns_someone_elses_or_deleted_text(person, other_person, queued):
    def search(user_id: uuid.UUID):
        with SessionLocal() as db:
            return [
                *retrieve_by_query(db=db, query=TEXT, user_id=user_id),
                *retrieve_by_document_type(
                    db=db, user_id=user_id, document_type=DocumentType.job_description
                ),
            ]

    document = prepare(person, queued)
    assert len(search(person.id)) == 2
    assert search(other_person.id) == []

    person.request("DELETE", f"/documents/{document['id']}")
    assert search(person.id) == []

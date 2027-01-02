import asyncio
import threading
import time
import uuid
from datetime import timedelta

import pytest
from sqlalchemy import text
from sqlalchemy.exc import OperationalError

from app.db.session import SessionLocal
from app.documents.enums import DocumentStatus
from app.documents.models import Document
from app.jobs.enums import JobStatus
from app.jobs.recovery import recover_jobs
from app.jobs.tasks import execute_job, only_one_at_a_time
from app.jobs.worker import WorkerSettings
from app.models.base import utc_now
from app.models.job import Job
from tests.test_documents import TEXT, queued  # noqa: F401


@pytest.fixture
def waiting(person, queued, monkeypatch):  # noqa: F811
    """A document whose job is queued but not run yet."""
    from app.jobs import queue

    monkeypatch.setattr("app.jobs.recovery.enqueue_job", queue.enqueue_job)
    document = person.upload(TEXT)
    person.post(f"/documents/{document['id']}/embed")
    return uuid.UUID(document["id"]), uuid.UUID(queued.pop())


def worker_stopped(document_id, job_id, *, minutes_ago, attempts=1):
    """Leave everything as a worker does that is killed halfway."""
    with SessionLocal() as db:
        db.get(Document, document_id).status = DocumentStatus.embedding
        job = db.get(Job, job_id)
        job.status, job.attempts = JobStatus.running, attempts
        job.started_at = utc_now() - timedelta(minutes=minutes_ago)
        db.commit()


def status_of(model, row_id):
    with SessionLocal() as db:
        return db.get(model, row_id).status


def test_an_interrupted_document_is_prepared_again(waiting, queued):  # noqa: F811
    document_id, job_id = waiting
    worker_stopped(document_id, job_id, minutes_ago=11)
    asyncio.run(recover_jobs())
    assert str(job_id) in queued

    asyncio.run(execute_job({}, str(job_id)))
    assert status_of(Document, document_id) == "indexed"
    assert status_of(Job, job_id) == "completed"


def test_a_job_that_is_still_running_is_left_alone(waiting, queued):  # noqa: F811
    document_id, job_id = waiting
    worker_stopped(document_id, job_id, minutes_ago=4)
    asyncio.run(recover_jobs())
    assert str(job_id) not in queued
    assert status_of(Job, job_id) == "running"


def test_after_the_last_try_the_user_can_start_again(person, waiting, queued):  # noqa: F811
    document_id, job_id = waiting
    worker_stopped(document_id, job_id, minutes_ago=11, attempts=3)
    asyncio.run(recover_jobs())
    assert status_of(Job, job_id) == "dead"
    assert status_of(Document, document_id) == "failed"
    assert person.post(f"/documents/{document_id}/embed").status_code == 202


def test_a_job_that_never_reached_the_queue_is_queued_later(waiting, queued):  # noqa: F811
    _, job_id = waiting
    asyncio.run(recover_jobs())
    assert str(job_id) not in queued  # new: probably still in the queue

    with SessionLocal() as db:
        db.execute(
            text("UPDATE jobs SET updated_at = now() - interval '6 minutes' WHERE id = :id"),
            {"id": job_id},
        )
        db.commit()
    asyncio.run(recover_jobs())
    assert str(job_id) in queued


def test_without_redis_the_job_is_kept(person, monkeypatch):
    async def down():
        raise ConnectionError("no redis")

    monkeypatch.setattr("app.jobs.queue.get_arq_pool", down)
    document = person.upload(TEXT)
    response = person.post(f"/documents/{document['id']}/embed")
    assert (response.status_code, response.json()["status"]) == (202, "pending")


def test_two_workers_take_turns_on_one_document():
    order = []

    def work(name):
        with only_one_at_a_time("doc"):
            order.append(f"{name} in")
            time.sleep(0.2)
            order.append(f"{name} out")

    threads = [threading.Thread(target=work, args=(n,)) for n in "ab"]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert [step.split()[1] for step in order] == ["in", "out", "in", "out"]

    with only_one_at_a_time("doc"), pytest.raises(OperationalError):
        with only_one_at_a_time("doc", wait_seconds=1):
            pass


def test_the_worker_runs_recovery_by_itself():
    (sweep,) = WorkerSettings.cron_jobs
    assert sweep.coroutine is recover_jobs and sweep.run_at_startup


def test_interviews_work_again_after_a_database_restart(person):
    url = f"/sessions/{person.new_session()}/interview"
    assert person.get(url).json()["status"] == "not_started"
    with SessionLocal() as db:
        db.execute(
            text(
                "SELECT pg_terminate_backend(pid) FROM pg_stat_activity "
                "WHERE datname = current_database() AND pid <> pg_backend_pid()"
            )
        )
    assert person.get(url).json()["status"] == "not_started"

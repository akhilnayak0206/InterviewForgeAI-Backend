import uuid

from sqlalchemy import JSON, Column, ForeignKey, String, Text
from sqlalchemy.dialects.postgresql import UUID as PG_UUID
from sqlmodel import Field

from app.models.base import CreatedAtMixin, UUIDPrimaryKeyMixin


class EvaluationRun(UUIDPrimaryKeyMixin, CreatedAtMixin, table=True):
    """One pass over the questions with one setup."""

    __tablename__ = "evaluation_runs"

    dataset: str = Field(sa_column=Column(String(128), nullable=False))
    # A fingerprint of the questions. Only runs with the same one can be compared.
    dataset_hash: str = Field(sa_column=Column(String(16), nullable=False))
    # Everything that can change the result: models, prompts, search, chunk size.
    setup: dict = Field(sa_column=Column(JSON, nullable=False))
    scores: dict = Field(default_factory=dict, sa_column=Column(JSON, nullable=False))


class EvaluationResult(UUIDPrimaryKeyMixin, CreatedAtMixin, table=True):
    """One question of one run."""

    __tablename__ = "evaluation_results"

    run_id: uuid.UUID = Field(
        sa_column=Column(
            PG_UUID(as_uuid=True), ForeignKey("evaluation_runs.id"), nullable=False, index=True
        )
    )
    question_id: str = Field(sa_column=Column(String(64), nullable=False))
    category: str = Field(sa_column=Column(String(64), nullable=False))
    scores: dict = Field(sa_column=Column(JSON, nullable=False))
    # Which part went wrong, or empty when all is well: search, answer, attack, marking, ...
    problem: str | None = Field(default=None, sa_column=Column(String(32)))
    # What was found, what the AI answered and why it got its marks.
    details: dict = Field(sa_column=Column(JSON, nullable=False))
    answer: str | None = Field(default=None, sa_column=Column(Text))

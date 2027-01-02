import uuid

from sqlalchemy import Column, Float, ForeignKey, String
from sqlalchemy.dialects.postgresql import UUID as PG_UUID
from sqlmodel import Field

from app.models.base import CreatedAtMixin, UUIDPrimaryKeyMixin


class AIUsage(UUIDPrimaryKeyMixin, CreatedAtMixin, table=True):
    """One call to an AI model. Holds numbers only, never the texts."""

    __tablename__ = "ai_usage"

    # Empty for work without a user, such as quality tests.
    user_id: uuid.UUID | None = Field(
        default=None,
        sa_column=Column(PG_UUID(as_uuid=True), ForeignKey("users.id"), index=True),
    )
    session_id: uuid.UUID | None = Field(
        default=None,
        sa_column=Column(PG_UUID(as_uuid=True), ForeignKey("interview_sessions.id"), index=True),
    )
    request_id: str = Field(sa_column=Column(String(64), nullable=False))
    purpose: str = Field(sa_column=Column(String(64), nullable=False))
    model: str = Field(sa_column=Column(String(128), nullable=False))
    input_tokens: int = 0
    output_tokens: int = 0
    duration_ms: int = 0
    estimated_cost_usd: float | None = Field(default=None, sa_column=Column(Float))
    error: str | None = Field(default=None, sa_column=Column(String(128)))

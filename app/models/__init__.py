"""Import every table model here for SQLModel metadata registration."""

from .ai_usage import AIUsage
from .base import CreatedAtMixin, MessageRole, SessionStatus, TimestampMixin, UUIDPrimaryKeyMixin
from .job import Job
from .message import Message
from .session import InterviewSession
from .user import User

__all__ = [
    "AIUsage",
    "User",
    "InterviewSession",
    "Message",
    "Job",
    "SessionStatus",
    "MessageRole",
    "UUIDPrimaryKeyMixin",
    "CreatedAtMixin",
    "TimestampMixin",
]

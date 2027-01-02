"""Finds the parts of a user's documents that help with a chat message."""

from __future__ import annotations

import logging
import uuid

from sqlmodel import col, select

from app.db.session import SessionLocal
from app.documents.chunk_models import DocumentChunk
from app.documents.enums import DocumentType
from app.documents.models import Document
from app.guardrails import DATA_RULE, as_data, find_injection
from app.rag.context_builder import build_context
from app.rag.retriever import RetrievedChunk, retrieve_by_query

logger = logging.getLogger(__name__)

# Measured with app/evaluation: with fewer, questions about resume and job together miss a part.
TOP_K = 6

NAMES = {DocumentType.resume: "resume", DocumentType.job_description: "job description"}


def chat_document_context(*, user_id: uuid.UUID, session_id: uuid.UUID, history: list[str]) -> str:
    """Text to add to the system prompt. Empty without documents, or when the search fails.

    The search uses the last three messages: an answer like "yes, in my last job" only makes
    sense together with what was said before it. That is the job of an AI query rewriter,
    without the extra AI call.
    """
    query = "\n".join(text[-1000:] for text in history[-3:])
    try:
        with SessionLocal() as db:
            has_documents = db.exec(
                select(DocumentChunk.id)
                .join(Document, col(Document.id) == col(DocumentChunk.document_id))
                .where(
                    DocumentChunk.user_id == user_id,
                    DocumentChunk.session_id == session_id,
                    col(Document.is_deleted).is_(False),
                )
                .limit(1)
            ).first()
            if not has_documents:
                return ""
            chunks = retrieve_by_query(
                db=db, query=query, user_id=user_id, session_id=session_id, top_k=TOP_K
            )
    except Exception as exc:
        logger.warning("Chat goes on without documents | error=%s", type(exc).__name__)
        return ""
    return describe(chunks)


def describe(chunks: list[RetrievedChunk]) -> str:
    """The found parts as text for the system prompt, marked as data."""
    parts = []
    for document_type, name in NAMES.items():
        text = build_context(
            [c for c in chunks if c.document_type == document_type], max_tokens=1000
        )
        if text:
            find_injection(text, source=name)
            parts.append(as_data(text, source=name))
    if not parts:
        return ""
    return (
        f"\n\nPARTS OF THE CANDIDATE'S DOCUMENTS that may fit the last messages:\n{DATA_RULE}\n\n"
        + "\n".join(parts)
        + "\n\nUse them when they help, for example to ask about a real project. Say nothing about "
        "experience that is neither in these parts nor in the conversation."
    )

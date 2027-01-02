"""Retriever - finds the parts of a user's documents that fit a question.

This is the core retrieval component of the RAG pipeline. It searches by meaning and by
exact words, merges both results and leaves out near-copies.

Not used, on purpose: a reranker, several rewritten queries, and AI compression. A user
has a few dozen chunks at most, so the searches already see nearly all of them, and each
of these would cost another AI call per question. Measure with app/evaluation first.

Design decisions:
    - user_id is REQUIRED on every call. This is a security constraint,
      not an optional filter. User A must never see User B's chunks.
    - Similarity threshold filters out low-quality matches. A chunk with
      0.15 cosine similarity is noise, not context.
    - Returns dataclass results (RetrievedChunk) so callers don't depend
      on ORM internals. The retriever is a clean boundary.
    - Query embedding uses the same model/version as stored chunks.
      Comparing vectors from different models produces garbage.
    - Deleting a document only marks it as deleted and keeps its chunks,
      so every query must leave out chunks of deleted documents.
    - For the "retrieve all context" pattern (no specific query), we use
      a lightweight approach: retrieve by document type without a query
      vector, ordered by chunk_index to preserve document structure.
"""

from __future__ import annotations

import json
import logging
import math
import time
import uuid
from dataclasses import dataclass
from enum import StrEnum

from sqlalchemy import text
from sqlmodel import Session, col, select

from app.documents.chunk_models import DocumentChunk
from app.documents.embedding_service import embed_texts
from app.documents.enums import DocumentType
from app.documents.models import Document

logger = logging.getLogger(__name__)

# -- Default retrieval parameters --
DEFAULT_TOP_K = 5
DEFAULT_SIMILARITY_THRESHOLD = 0.3

# How many chunks each search offers before the best are picked.
CANDIDATES = 20

# Two chunks that are more similar than this say the same thing.
COPY_SIMILARITY = 0.95


@dataclass(frozen=True)
class RetrievedChunk:
    """A chunk returned by the retriever with its similarity score.

    Attributes:
        chunk_id: Unique ID of the chunk.
        document_id: Parent document ID.
        document_type: "resume" or "job_description".
        chunk_index: Position within the original document.
        chunk_text: The actual text content.
        similarity: Cosine similarity score (0.0 to 1.0). Higher = more relevant.
        token_count: Number of tokens in this chunk.
    """

    chunk_id: uuid.UUID
    document_id: uuid.UUID
    document_type: str
    chunk_index: int
    chunk_text: str
    similarity: float
    token_count: int


class SearchMode(StrEnum):
    """hybrid is for the app; the other two are for comparing (see app/evaluation)."""

    hybrid = "hybrid"
    vector = "vector"
    keyword = "keyword"


def retrieve_by_query(
    *,
    db: Session,
    query: str,
    user_id: uuid.UUID,
    document_type: DocumentType | None = None,
    session_id: uuid.UUID | None = None,
    top_k: int = DEFAULT_TOP_K,
    similarity_threshold: float = DEFAULT_SIMILARITY_THRESHOLD,
    mode: SearchMode = SearchMode.hybrid,
) -> list[RetrievedChunk]:
    """Find the chunks that fit a query best, by meaning and by exact words.

    Flow:
        1. Search by meaning (vectors) and by words (PostgreSQL full-text search).
        2. Merge both rankings (see _merge).
        3. Take the top_k best, leaving out near-copies (see _without_copies).

    Why both: "PostgreSQL" and "MySQL" have similar vectors although they are different
    requirements, while "led a team" and "managed people" share no word. Each search
    finds what the other one misses.

    If one search fails, for example because the embedding service is down, the other
    one answers alone. Only when both fail is the error raised.

    user_id is REQUIRED: both searches only ever look at this user's chunks.
    """
    started = time.perf_counter()
    filters = {"user_id": user_id, "document_type": document_type, "session_id": session_id}
    searches = {
        SearchMode.vector: lambda: _vector_search(
            db=db,
            query_vector=embed_texts([query]).embeddings[0],
            similarity_threshold=similarity_threshold,
            **filters,
        ),
        SearchMode.keyword: lambda: _keyword_search(db=db, query=query, **filters),
    }

    rankings: dict[str, list[_Candidate]] = {}
    failure: Exception | None = None
    for name, search in searches.items():
        if mode not in (name, SearchMode.hybrid):
            continue
        try:
            # A savepoint: a failed query must not break the transaction for the other search.
            with db.begin_nested():
                rankings[name] = search()
        except Exception as exc:
            failure = exc
            logger.warning("Document search failed | part=%s | error=%s", name, type(exc).__name__)
    if not rankings and failure:
        raise failure

    results = _without_copies(_merge(list(rankings.values())), top_k)
    logger.info(
        "Document search | mode=%s | type=%s | found=%s | used=%d | best_similarity=%.2f | ms=%d",
        mode,
        document_type or "all",
        {str(name): len(found) for name, found in rankings.items()},
        len(results),
        max((c.similarity for c in results), default=0.0),
        (time.perf_counter() - started) * 1000,
    )
    return results


def retrieve_by_document_type(
    *,
    db: Session,
    user_id: uuid.UUID,
    document_type: DocumentType,
    session_id: uuid.UUID | None = None,
    top_k: int = DEFAULT_TOP_K,
) -> list[RetrievedChunk]:
    """Retrieve all chunks for a user filtered by document type.

    Unlike retrieve_by_query, this does NOT use semantic search.
    It returns chunks ordered by chunk_index (document order).

    This is useful when you want ALL resume chunks or ALL JD chunks
    without a specific query - e.g., on the first turn when you want
    to inject full document context into the prompt.

    Args:
        db: Database session.
        user_id: REQUIRED. Only retrieve this user's chunks.
        document_type: "resume" or "job_description".
        session_id: Optional - only chunks linked to this session.
        top_k: Maximum chunks to return.

    Returns:
        List of RetrievedChunk ordered by chunk_index (document order).
        Similarity is set to 1.0 since no query-based ranking is applied.
    """
    stmt = (
        select(DocumentChunk)
        .where(
            DocumentChunk.user_id == user_id,
            DocumentChunk.document_type == document_type.value,
            col(DocumentChunk.document_id).in_(
                select(Document.id).where(col(Document.is_deleted).is_(False))
            ),
        )
        .order_by(col(DocumentChunk.chunk_index))
        .limit(top_k)
    )

    if session_id is not None:
        stmt = stmt.where(DocumentChunk.session_id == session_id)

    chunks = db.exec(stmt).all()

    results = [
        RetrievedChunk(
            chunk_id=chunk.id,
            document_id=chunk.document_id,
            document_type=chunk.document_type,
            chunk_index=chunk.chunk_index,
            chunk_text=chunk.chunk_text,
            similarity=1.0,  # no query-based ranking
            token_count=chunk.token_count,
        )
        for chunk in chunks
    ]

    logger.info(
        "Retrieved %d chunks | user=%s | type=%s | method=by_document_type",
        len(results),
        user_id,
        document_type.value,
    )

    return results


@dataclass(eq=False)
class _Candidate:
    chunk: RetrievedChunk
    vector: list[float]  # length 1, so the product of two is their cosine similarity
    score: float = 0.0


def _vector_search(
    *, db: Session, query_vector: list[float], similarity_threshold: float, **filters
) -> list[_Candidate]:
    """Chunks with a similar meaning, best first.

    <=> is pgvector's cosine distance: 0 for the same direction. Similarity is 1 - distance.
    """
    return _search(
        db,
        where="1 - (embedding <=> CAST(:query_vector AS vector)) >= :threshold",
        order="embedding <=> CAST(:query_vector AS vector)",
        similarity="1 - (embedding <=> CAST(:query_vector AS vector))",
        params={"query_vector": str(query_vector), "threshold": similarity_threshold},
        **filters,
    )


def _keyword_search(*, db: Session, query: str, **filters) -> list[_Candidate]:
    """Chunks that contain words of the query, best first.

    PostgreSQL reduces words to their stem ("projects" finds "project") and skips words
    like "the". The words are joined with OR, because few chunks contain all of them.

    The text is indexed on the fly. That is fast enough, because user_id leaves only the
    chunks of one person. With very large documents, a stored tsvector column with a GIN
    index would be the next step.
    """
    return _search(
        db,
        where="to_tsvector('english', chunk_text) @@ words.any_word",
        order="ts_rank_cd(to_tsvector('english', chunk_text), words.any_word) DESC, chunk_index",
        similarity="0",
        tables=""", (
            SELECT string_agg(quote_literal(lexeme), ' | ')::tsquery AS any_word
            FROM unnest(to_tsvector('english', :query))
        ) AS words""",
        params={"query": query},
        **filters,
    )


def _search(
    db: Session,
    *,
    where: str,
    order: str,
    similarity: str,
    params: dict,
    user_id: uuid.UUID,
    document_type: DocumentType | None,
    session_id: uuid.UUID | None,
    tables: str = "",
) -> list[_Candidate]:
    """Run one search. The filters are here, so that no search can forget them.

    Raw SQL, because SQLAlchemy has no operators for pgvector. The SQL pieces come from
    this file only; everything from outside is a bound parameter.
    """
    conditions = [
        "user_id = :user_id",
        "document_id IN (SELECT id FROM documents WHERE NOT is_deleted)",
        where,
    ]
    params = params | {"user_id": str(user_id), "limit": CANDIDATES}
    if document_type is not None:
        conditions.append("document_type = :document_type")
        params["document_type"] = document_type.value
    if session_id is not None:
        conditions.append("session_id = :session_id")
        params["session_id"] = str(session_id)

    rows = db.execute(
        text(f"""
            SELECT id, document_id, document_type, chunk_index, chunk_text, token_count,
                   CAST(embedding AS text) AS vector, {similarity} AS similarity
            FROM document_chunks{tables}
            WHERE {" AND ".join(conditions)}
            ORDER BY {order}
            LIMIT :limit
        """),
        params,
    ).all()
    return [
        _Candidate(
            chunk=RetrievedChunk(
                chunk_id=row.id,
                document_id=row.document_id,
                document_type=row.document_type,
                chunk_index=row.chunk_index,
                chunk_text=row.chunk_text,
                similarity=float(row.similarity),
                token_count=row.token_count,
            ),
            vector=_unit(json.loads(row.vector)),
        )
        for row in rows
    ]


def _merge(rankings: list[list[_Candidate]]) -> list[_Candidate]:
    """Combine rankings by position ("reciprocal rank fusion").

    A similarity of 0.7 and a word rank of 0.1 cannot be compared, but positions can:
    each list gives 1 / (60 + position) points. A chunk that is in both lists adds them up.
    60 is the usual constant; it keeps the first place from counting too much.
    """
    merged: dict[uuid.UUID, _Candidate] = {}
    for ranking in rankings:
        for position, candidate in enumerate(ranking, start=1):
            kept = merged.setdefault(candidate.chunk.chunk_id, candidate)
            kept.score += 1 / (60 + position)
    return sorted(merged.values(), key=lambda c: c.score, reverse=True)


def _without_copies(candidates: list[_Candidate], top_k: int) -> list[RetrievedChunk]:
    """The best chunks, where a near-copy of a better one only fills a place left empty.

    Otherwise two versions of the same resume would take every place. This is a simple form
    of "maximal marginal relevance" (MMR): that formula weighs relevance against difference
    for every pick, and needs tuning to remove copies reliably.
    """
    picked: list[_Candidate] = []
    copies: list[_Candidate] = []
    for candidate in candidates:
        is_copy = any(math.sumprod(candidate.vector, p.vector) > COPY_SIMILARITY for p in picked)
        (copies if is_copy else picked).append(candidate)
    return [candidate.chunk for candidate in (picked + copies)[:top_k]]


def _unit(vector: list[float]) -> list[float]:
    length = math.hypot(*vector) or 1.0
    return [value / length for value in vector]

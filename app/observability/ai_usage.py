"""Stores every AI call: who it was for, why, which model, tokens, time and cost.

Where the calls come from:
    interview   LangChain calls the AIUsageRecorder below. LangGraph adds the name of the
                running step to each call, and that becomes the purpose.
    chat        the provider calls record_ai_call() when the stream ends.
    embeddings  the embedding service does the same.

Recording must never break the feature it watches, so every error here is only logged.
"""

from __future__ import annotations

import asyncio
import logging
import time
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from typing import Any

from langchain_core.callbacks import AsyncCallbackHandler

from app.core.config import settings
from app.db.session import SessionLocal
from app.models.ai_usage import AIUsage
from app.observability.logs import request_id
from app.observability.metrics import AI_COST, AI_SECONDS, AI_TOKENS

logger = logging.getLogger(__name__)

# (user_id, session_id) of the person the current work is for.
_owner: ContextVar[tuple[uuid.UUID | None, uuid.UUID | None]] = ContextVar(
    "ai_usage_owner", default=(None, None)
)


def set_ai_usage_owner(user_id: uuid.UUID | None, session_id: uuid.UUID | None) -> None:
    """AI calls from here on, in this request or job, belong to this user and session."""
    _owner.set((user_id, session_id))


def estimated_cost(model: str, input_tokens: int, output_tokens: int) -> float | None:
    """Cost at the list price, or None for a model without a known price."""
    price = settings.AI_PRICES.get(model)
    if price is None:
        return None
    return (input_tokens * price[0] + output_tokens * price[1]) / 1_000_000


def record_ai_call(
    *,
    purpose: str,
    model: str,
    started: float,
    input_tokens: int = 0,
    output_tokens: int = 0,
    error: BaseException | None = None,
) -> None:
    """Store one finished call. `started` is the time.perf_counter() from before it."""
    seconds = time.perf_counter() - started
    cost = estimated_cost(model, input_tokens, output_tokens)
    user_id, session_id = _owner.get()
    # Only the kind of error: the full text can contain parts of the prompt.
    failure = type(error).__name__ if error else None

    AI_SECONDS.labels(purpose, model, "error" if error else "ok").observe(seconds)
    AI_TOKENS.labels(purpose, model, "input").inc(input_tokens)
    AI_TOKENS.labels(purpose, model, "output").inc(output_tokens)
    AI_COST.labels(purpose, model).inc(cost or 0)
    logger.info(
        "AI call | purpose=%s | model=%s | in=%d | out=%d | ms=%d | error=%s",
        purpose,
        model,
        input_tokens,
        output_tokens,
        seconds * 1000,
        failure,
    )
    try:
        with SessionLocal() as db:
            db.add(
                AIUsage(
                    user_id=user_id,
                    session_id=session_id,
                    request_id=request_id.get(),
                    purpose=purpose[:64],
                    model=model[:128],
                    input_tokens=input_tokens,
                    output_tokens=output_tokens,
                    duration_ms=int(seconds * 1000),
                    estimated_cost_usd=cost,
                    error=failure,
                )
            )
            db.commit()
    except Exception:
        logger.exception("Could not store an AI call")


@contextmanager
def timed_ai_call(purpose: str, model: str) -> Iterator[dict[str, int]]:
    """Record the call made inside the block. Put its token counts into the yielded dict."""
    started, tokens = time.perf_counter(), {}
    error: Exception | None = None
    try:
        yield tokens
    except Exception as exc:  # not when the user presses Stop: that is no failure
        error = exc
        raise
    finally:
        record_ai_call(purpose=purpose, model=model, started=started, error=error, **tokens)


class AIUsageRecorder(AsyncCallbackHandler):
    """Records every model call of a LangGraph run.

    A call that falls back to the second model is two calls: one failed, one successful.
    """

    def __init__(self) -> None:
        self._running: dict[uuid.UUID, tuple[str, str, float]] = {}

    async def on_chat_model_start(
        self, serialized: dict, messages: Any, *, run_id: uuid.UUID, metadata=None, **kwargs: Any
    ) -> None:
        metadata = metadata or {}
        self._running[run_id] = (
            metadata.get("langgraph_node", "other"),
            metadata.get("ls_model_name", "unknown"),
            time.perf_counter(),
        )

    async def on_llm_end(self, response: Any, *, run_id: uuid.UUID, **kwargs: Any) -> None:
        usage = {}
        if response.generations and response.generations[0]:
            message = getattr(response.generations[0][0], "message", None)
            usage = getattr(message, "usage_metadata", None) or {}
        await self._finish(
            run_id,
            input_tokens=usage.get("input_tokens", 0),
            output_tokens=usage.get("output_tokens", 0),
        )

    async def on_llm_error(self, error: BaseException, *, run_id: uuid.UUID, **kwargs: Any) -> None:
        await self._finish(run_id, error=error)

    async def _finish(self, run_id: uuid.UUID, **result: Any) -> None:
        if run := self._running.pop(run_id, None):
            purpose, model, started = run
            await asyncio.to_thread(
                record_ai_call, purpose=purpose, model=model, started=started, **result
            )

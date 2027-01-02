from __future__ import annotations

import logging
import uuid
from collections.abc import AsyncGenerator
from typing import Any, Optional

from fastapi import APIRouter, Depends, Request
from fastapi.responses import StreamingResponse
from langgraph.types import Command
from pydantic import BaseModel, Field
from sqlmodel import Session

from app.core.deps import get_current_active_user
from app.core.sse import sse_error, sse_event
from app.db.session import get_db
from app.models.base import MessageRole
from app.models.user import User
from app.redis.deps import rate_limit_chat
from app.schemas.message import MessageCreate
from app.services import message_service, session_service

from app.core.graph import get_interview_graph
from app.observability.ai_usage import AIUsageRecorder, set_ai_usage_owner

logger = logging.getLogger(__name__)

router = APIRouter(
    prefix="/sessions/{session_id}/interview",
    tags=["interview-workflow"],
)

# Both are saved as messages, which end at this length. The website shows the same limit.
MAX_TEXT_CHARS = 50_000


class InterviewTurnRequest(BaseModel):
    """
    Request body for an interview turn.

    Turn 1 (start): provide resume_text (and optionally max_questions)
    Turn 2+: provide answer
    """

    resume_text: Optional[str] = Field(
        default=None,
        min_length=50,
        max_length=MAX_TEXT_CHARS,
        description="Resume text — required on the first turn only",
    )

    answer: Optional[str] = Field(
        default=None,
        min_length=1,
        max_length=MAX_TEXT_CHARS,
        description="Answer to the current question — required on subsequent turns",
    )

    max_questions: int = Field(
        default=5,
        ge=1,
        le=20,
        description="Number of questions to ask (default 5, max 20)",
    )

# ============================================================================
# Streaming Helper
# ============================================================================
def _interview_status(state: Any) -> str:
    """Where the interview stands, from its saved workflow state."""
    if state.values.get("is_complete"):
        return "completed"
    if any(task.interrupts for task in state.tasks):
        return "waiting_for_answer"
    if state.next:
        return "interrupted"
    return "not_started"


def _turn_result(state: Any) -> dict[str, Any]:
    """The part of the state a client needs to show the interview."""
    values = state.values
    result: dict[str, Any] = {"is_complete": values.get("is_complete", False)}

    if _interview_status(state) == "waiting_for_answer":
        result["current_question"] = values.get("current_question")
        result["question_number"] = values.get("question_number", 0)
        result["max_questions"] = values.get("max_questions", 5)

    if values.get("current_feedback"):
        result["previous_feedback"] = values.get("current_feedback")
        result["previous_score"] = values.get("current_score")

    if values.get("is_complete"):
        result["final_report"] = values.get("final_report")
        scores = values.get("scores", [])
        result["average_score"] = round(sum(scores) / len(scores)) if scores else 0

    return result


async def _stream_interview_turn(
    *,
    graph,
    session_id: str,
    user_id: str,
    body: InterviewTurnRequest,
    db: Session,
) -> AsyncGenerator[str, None]:
    """
    Stream one interview turn as SSE events.

    Determines whether this is a first turn (start) or subsequent turn
    (answer) based on the graph's checkpoint state:
      - No checkpoint exists → first turn → persist resume_text as user message, invoke with initial state
      - Checkpoint exists with interrupt → subsequent turn → persist answer as user message, resume with answer
      - Checkpoint exists without interrupt → the last turn failed → continue it, body is ignored
    """

    config = {"configurable": {"thread_id": session_id}, "callbacks": [AIUsageRecorder()]}
    set_ai_usage_owner(uuid.UUID(user_id), uuid.UUID(session_id))

    try:
        # Check if there's an existing checkpoint with a pending interrupt
        state = await graph.aget_state(config)
        status = _interview_status(state)

        if status == "completed":
            yield sse_error("This interview is already completed. Start a new session.")
            return

        run_input: Any
        if status == "waiting_for_answer":
            if not body.answer:
                yield sse_error("Answer is required for this turn.")
                return

            # Persist the user's answer so it appears in the session history.
            message_service.create_message(
                session=db,
                session_id=uuid.UUID(session_id),
                message_in=MessageCreate(role=MessageRole.user, content=body.answer),
            )
            logger.info("Resuming interview | session=%s", session_id)
            run_input = Command(resume=body.answer)

        elif status == "interrupted":
            # The last turn failed or was cut off. None continues from the step that did not finish,
            # with the resume or answer that is already saved, so nothing is stored twice.
            logger.info("Continuing interrupted interview | session=%s", session_id)
            run_input = None

        else:
            if not body.resume_text:
                yield sse_error("Resume text is required to start an interview.")
                return

            # Persist the user's resume so it appears in the session history.
            message_service.create_message(
                session=db,
                session_id=uuid.UUID(session_id),
                message_in=MessageCreate(role=MessageRole.user, content=body.resume_text),
            )
            logger.info("Starting interview | session=%s", session_id)
            run_input = {
                "session_id": session_id,
                "user_id": user_id,
                "resume_text": body.resume_text,
                "max_questions": body.max_questions,
            }

        async for chunk in graph.astream(run_input, config=config, stream_mode="updates"):
            node_name, node_output = next(iter(chunk.items()))
            yield sse_event("stage", {
                "stage": node_name,
                "data": _sanitize_output(node_output),
            })

        # — After stream completes, build the done event —
        yield sse_event("done", _turn_result(await graph.aget_state(config)))

    except Exception as exc:
        logger.exception("Interview workflow failed | session=%s: %s", session_id, exc)
        # The details are in the log. They can contain parts of a prompt.
        yield sse_error("The AI could not finish this step. Please try again.")

def _sanitize_output(node_output: dict | None | tuple) -> dict:
    """
    Remove internal fields from node output before sending to the frontend.
    The frontend doesn't need session_id, user_id, or internal routing fields.
    """
    if node_output is None:
        return {}
    if isinstance(node_output, tuple):
        return {}
    exclude_keys = {"session_id", "user_id", "is_first_turn", "error"}
    return {k: v for k, v in node_output.items() if k not in exclude_keys}


# ============================================================================
# Route
# ============================================================================


@router.get(
    "",
    summary="Get the current state of an interview",
)
async def get_interview(
    session_id: uuid.UUID,
    graph: Any = Depends(get_interview_graph),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_active_user),
) -> dict[str, Any]:
    """
    Same fields as the "done" event plus `status`, so a client can continue after a reload:
      - not_started
      - waiting_for_answer
      - interrupted: the last turn failed or was cut off; POST again to continue it
      - completed
    """
    session_service.get_session_for_user(
        session=db,
        session_id=session_id,
        user_id=current_user.id,
    )
    state = await graph.aget_state({"configurable": {"thread_id": str(session_id)}})
    return {"status": _interview_status(state), **_turn_result(state)}


@router.post(
    "",
    summary="Run one interview turn (start or answer)",
    dependencies=[Depends(rate_limit_chat)],
)
async def interview_turn(
    session_id: uuid.UUID,
    body: InterviewTurnRequest,
    graph: Any = Depends(get_interview_graph),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_active_user),
):
    """
    Single endpoint for the entire interview lifecycle.

    Turn 1: Send resume_text to start the interview.
    Turn 2+: Send answer to answer the current question.

    Returns an SSE stream with stage events and a final done event.
    The done event contains the current question (if continuing) or
    the final report (if complete).
    """

    # --- Auth: verify session ownership ------------------------------------

    session_service.get_session_for_user(
        session=db,
        session_id=session_id,
        user_id=current_user.id,
    )

    # --- Stream the interview turn -----------------------------------------

    stream = _stream_interview_turn(
        graph=graph,
        session_id=str(session_id),
        user_id=str(current_user.id),
        body=body,
        db=db,
    )

    return StreamingResponse(
        stream,
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "X-Accel-Buffering": "no",
        },
    )

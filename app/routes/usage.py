from __future__ import annotations

import uuid
from datetime import timedelta

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel
from sqlmodel import Session, func, select

from app.core.deps import get_current_active_user
from app.db.session import get_db
from app.models.ai_usage import AIUsage
from app.models.base import utc_now
from app.models.user import User

router = APIRouter(prefix="/usage", tags=["AI usage"])


class UsageTotals(BaseModel):
    calls: int
    failed_calls: int
    input_tokens: int
    output_tokens: int
    estimated_cost_usd: float


class UsageResponse(UsageTotals):
    days: int
    by_purpose: dict[str, UsageTotals]
    by_model: dict[str, UsageTotals]


@router.get("", response_model=UsageResponse, summary="Your own AI usage")
def get_usage(
    days: int = Query(30, ge=1, le=365),
    session_id: uuid.UUID | None = Query(None, description="Only this interview session"),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_active_user),
):
    """AI calls, tokens and estimated cost, in total and by purpose and model."""

    def totals(group=None) -> dict[str, UsageTotals]:
        numbers = [
            func.count().label("calls"),
            func.count(AIUsage.error).label("failed_calls"),
            func.coalesce(func.sum(AIUsage.input_tokens), 0).label("input_tokens"),
            func.coalesce(func.sum(AIUsage.output_tokens), 0).label("output_tokens"),
            func.coalesce(func.sum(AIUsage.estimated_cost_usd), 0).label("estimated_cost_usd"),
        ]
        query = select(*([group.label("name")] if group is not None else []), *numbers).where(
            AIUsage.user_id == current_user.id,
            AIUsage.created_at >= utc_now() - timedelta(days=days),
        )
        if session_id:
            query = query.where(AIUsage.session_id == session_id)
        if group is not None:
            query = query.group_by(group)
        rows = [dict(row._mapping) for row in db.execute(query)]
        return {row.pop("name", "all"): UsageTotals(**row) for row in rows}

    return UsageResponse(
        days=days,
        **totals()["all"].model_dump(),
        by_purpose=totals(AIUsage.purpose),
        by_model=totals(AIUsage.model),
    )

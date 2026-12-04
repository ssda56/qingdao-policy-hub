from __future__ import annotations

import re
from datetime import datetime
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Request
from fastapi.responses import HTMLResponse
from fastapi.templating import Jinja2Templates
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.ai.schemas import PolicyCategory
from app.db.models import Policy, PolicyAIInterpretation, PolicyStatus
from app.db.session import get_db
from app.matching.engine import (
    PublishedPolicySnapshot,
    QuestionnaireInput,
    aggregate_published_policies,
    policy_matches_user,
    published_policy_cache,
)
from app.notifiers.subscriptions import subscribe_email, unsubscribe_email

router = APIRouter()
templates = Jinja2Templates(directory="web/templates")
CACHE_KEY = "published_policies_v1"
EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


class SubscribeRequest(BaseModel):
    email: str = Field(min_length=3, max_length=255)
    categories: list[PolicyCategory] = Field(default_factory=list)

    @field_validator("email")
    @classmethod
    def validate_email(cls, value: str) -> str:
        normalized = value.strip().lower()
        if not EMAIL_RE.match(normalized):
            raise ValueError("Invalid email address")
        return normalized


@router.get("/", response_class=HTMLResponse)
async def index(request: Request) -> HTMLResponse:
    return templates.TemplateResponse(request, "index.html")


async def _load_published_snapshots(db: AsyncSession) -> list[PublishedPolicySnapshot]:
    cached = published_policy_cache.get(CACHE_KEY)
    if cached is not None:
        return cached

    stmt = (
        select(Policy, PolicyAIInterpretation)
        .join(
            PolicyAIInterpretation,
            (PolicyAIInterpretation.policy_id == Policy.id)
            & (PolicyAIInterpretation.is_active.is_(True)),
        )
        .where(
            Policy.status == PolicyStatus.PUBLISHED.value,
            or_(Policy.deadline_at.is_(None), Policy.deadline_at >= datetime.now()),
        )
        .order_by(Policy.published_at.desc())
    )
    rows = (await db.execute(stmt)).all()
    snapshots = [
        PublishedPolicySnapshot(
            policy_id=policy.id,
            title=policy.title,
            original_url=policy.original_url,
            category=interp.category,
            one_line_summary=interp.one_line_summary,
            benefits=interp.benefits,
            hard_requirements=interp.hard_requirements,
            apply_process=interp.apply_process,
            precautions=interp.precautions,
            min_education_rank=interp.min_education_rank,
            max_graduation_years=interp.max_graduation_years,
            allowed_statuses=interp.allowed_statuses,
            min_ss_months=interp.min_ss_months,
            req_hukou=interp.req_hukou,
            req_no_housing=interp.req_no_housing,
            max_age=interp.max_age,
            published_at=policy.published_at,
            deadline_at=policy.deadline_at,
        )
        for policy, interp in rows
    ]
    published_policy_cache[CACHE_KEY] = snapshots
    return snapshots


@router.post("/api/public/subscribe")
async def subscribe(
    payload: SubscribeRequest,
    db: Annotated[AsyncSession, Depends(get_db)],
) -> dict[str, Any]:
    subscription = await subscribe_email(db, payload.email, list(payload.categories))
    return {
        "email": subscription.email,
        "subscribed": True,
        "categories": subscription.categories,
    }


@router.get("/unsubscribe", response_class=HTMLResponse)
async def unsubscribe_page(
    request: Request,
    token: str,
    db: Annotated[AsyncSession, Depends(get_db)],
) -> HTMLResponse:
    subscription = await unsubscribe_email(db, token)
    if subscription is None:
        return templates.TemplateResponse(
            request,
            "unsubscribe.html",
            {"success": False, "message": "退订链接无效或已失效。"},
            status_code=400,
        )
    return templates.TemplateResponse(
        request,
        "unsubscribe.html",
        {"success": True, "message": "已停止发送政策提醒邮件。"},
    )


@router.post("/api/public/match")
async def match_policies(
    payload: QuestionnaireInput,
    db: Annotated[AsyncSession, Depends(get_db)],
) -> dict[str, Any]:
    snapshots = await _load_published_snapshots(db)
    matched = [item for item in snapshots if policy_matches_user(item, payload)]
    items = aggregate_published_policies(matched)
    return {"total": len(items), "items": items}

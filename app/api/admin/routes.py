from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Annotated, Any, Literal

import bcrypt
import jwt
from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from fastapi.responses import HTMLResponse
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from fastapi.templating import Jinja2Templates
from pydantic import BaseModel, Field
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.ai.clients import DeepSeekClient
from app.ai.schemas import (
    EDUCATION_RANK_MAP,
    EducationLevel,
    EmploymentStatus,
    PolicyCategory,
)
from app.collectors.dedup import extract_batch_number, extract_policy_series
from app.core.config import get_settings
from app.db.models import (
    CollectorRun,
    Policy,
    PolicyAIInterpretation,
    PolicyAuditLog,
    PolicySource,
    PolicyStatus,
)
from app.db.session import get_db
from app.matching.engine import invalidate_policy_cache
from app.notifiers.email_notifier import enqueue_policy_notifications
from app.pipeline import apply_interpretation, mark_ai_failed, mark_ai_processing

router = APIRouter(prefix="/api/admin", tags=["admin"])
page_router = APIRouter()
bearer = HTTPBearer(auto_error=False)
templates = Jinja2Templates(directory="web/templates")


def require_admin(
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer)],
) -> str:
    if credentials is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Missing bearer token",
            headers={"WWW-Authenticate": "Bearer"},
        )
    settings = get_settings()
    try:
        payload = jwt.decode(
            credentials.credentials,
            settings.jwt_secret_key,
            algorithms=["HS256"],
        )
    except jwt.PyJWTError as exc:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid token",
            headers={"WWW-Authenticate": "Bearer"},
        ) from exc
    subject = payload.get("sub")
    if not isinstance(subject, str):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid subject",
            headers={"WWW-Authenticate": "Bearer"},
        )
    return subject


class LoginRequest(BaseModel):
    username: str = Field(min_length=1, max_length=128)
    password: str = Field(min_length=1, max_length=256)


class LoginResponse(BaseModel):
    access_token: str
    token_type: Literal["bearer"] = "bearer"
    expires_in: int


class ReviewDecision(BaseModel):
    decision: Literal["APPROVE", "REJECT"]
    comment: str | None = Field(default=None, max_length=1000)


class UnpublishRequest(BaseModel):
    comment: str | None = Field(default=None, max_length=1000)


class AdminInterpretationUpdate(BaseModel):
    category: PolicyCategory
    one_line_summary: str = Field(min_length=5, max_length=300)
    benefits: str = Field(min_length=2, max_length=1000)
    hard_requirements: list[str] = Field(min_length=1)
    apply_process: str = Field(min_length=2, max_length=1500)
    precautions: list[str] = Field(default_factory=list)
    min_education: EducationLevel | None = None
    max_graduation_years: int | None = Field(default=None, ge=0, le=20)
    allowed_statuses: list[EmploymentStatus] = Field(default_factory=list)
    min_social_security_months: int = Field(default=0, ge=0, le=60)
    requires_qingdao_hukou: bool = False
    requires_no_local_housing: bool = False
    max_age: int | None = Field(default=None, ge=18, le=65)


def _iso(value: datetime | None) -> str | None:
    return value.isoformat() if value is not None else None


def _interpretation_payload(
    interpretation: PolicyAIInterpretation | None,
) -> dict[str, Any] | None:
    if interpretation is None:
        return None
    return {
        "id": interpretation.id,
        "category": interpretation.category,
        "one_line_summary": interpretation.one_line_summary,
        "benefits": interpretation.benefits,
        "hard_requirements": interpretation.hard_requirements,
        "apply_process": interpretation.apply_process,
        "precautions": interpretation.precautions,
        "min_education_rank": interpretation.min_education_rank,
        "max_graduation_years": interpretation.max_graduation_years,
        "allowed_statuses": interpretation.allowed_statuses,
        "min_social_security_months": interpretation.min_ss_months,
        "requires_qingdao_hukou": interpretation.req_hukou,
        "requires_no_local_housing": interpretation.req_no_housing,
        "max_age": interpretation.max_age,
        "model_name": interpretation.model_name,
        "prompt_version": interpretation.prompt_version,
        "confidence_score": interpretation.confidence_score,
    }


def _policy_payload(
    policy: Policy,
    interpretation: PolicyAIInterpretation | None,
) -> dict[str, Any]:
    series_title, series_key, batch_label = extract_policy_series(policy.title)
    return {
        "id": policy.id,
        "series_title": series_title,
        "series_key": series_key,
        "batch_label": batch_label,
        "source_id": policy.source_id,
        "title": policy.title,
        "original_url": policy.original_url,
        "content_type": policy.content_type,
        "media_urls": policy.media_urls,
        "raw_content": policy.raw_content,
        "status": policy.status,
        "created_at": _iso(policy.created_at),
        "published_at": _iso(policy.published_at),
        "deadline_at": _iso(policy.deadline_at),
        "interpretation": _interpretation_payload(interpretation),
    }


async def _get_policy(db: AsyncSession, policy_id: int) -> Policy:
    policy = (await db.execute(select(Policy).where(Policy.id == policy_id))).scalar_one_or_none()
    if policy is None:
        raise HTTPException(status_code=404, detail="Policy not found")
    return policy


async def _get_active_interpretation(
    db: AsyncSession,
    policy_id: int,
) -> PolicyAIInterpretation | None:
    result = await db.execute(
        select(PolicyAIInterpretation).where(
            PolicyAIInterpretation.policy_id == policy_id,
            PolicyAIInterpretation.is_active.is_(True),
        )
    )
    return result.scalars().first()


@router.post("/login", response_model=LoginResponse)
async def login(body: LoginRequest) -> LoginResponse:
    settings = get_settings()
    password_ok = False
    if settings.admin_password_hash and body.username == settings.admin_username:
        try:
            password_ok = bcrypt.checkpw(
                body.password.encode("utf-8"),
                settings.admin_password_hash.encode("utf-8"),
            )
        except ValueError:
            password_ok = False
    if not password_ok:
        raise HTTPException(status_code=401, detail="Invalid username or password")
    now = datetime.now(UTC)
    expires_in = settings.jwt_expire_minutes * 60
    token = jwt.encode(
        {
            "sub": settings.admin_username,
            "iat": now,
            "exp": now + timedelta(seconds=expires_in),
        },
        settings.jwt_secret_key,
        algorithm="HS256",
    )
    return LoginResponse(
        access_token=token,
        expires_in=expires_in,
    )


@router.get("/policies")
async def list_policies(
    _reviewer: Annotated[str, Depends(require_admin)],
    db: Annotated[AsyncSession, Depends(get_db)],
    status_filter: Annotated[PolicyStatus | None, Query(alias="status")] = None,
) -> list[dict[str, Any]]:
    stmt = (
        select(Policy, PolicyAIInterpretation)
        .outerjoin(
            PolicyAIInterpretation,
            (PolicyAIInterpretation.policy_id == Policy.id)
            & (PolicyAIInterpretation.is_active.is_(True)),
        )
        .order_by(Policy.created_at.desc())
    )
    if status_filter is not None:
        stmt = stmt.where(Policy.status == status_filter.value)
    rows = (await db.execute(stmt)).all()
    return [
        {
            "id": policy.id,
            "series_title": extract_policy_series(policy.title)[0],
            "series_key": extract_policy_series(policy.title)[1],
            "batch_label": extract_policy_series(policy.title)[2],
            "title": policy.title,
            "status": policy.status,
            "content_type": policy.content_type,
            "created_at": _iso(policy.created_at),
            "published_at": _iso(policy.published_at),
            "deadline_at": _iso(policy.deadline_at),
            "category": interpretation.category if interpretation is not None else None,
            "one_line_summary": (
                interpretation.one_line_summary if interpretation is not None else None
            ),
            "has_interpretation": interpretation is not None,
        }
        for policy, interpretation in rows
    ]


@router.get("/policies/{policy_id}")
async def get_policy(
    policy_id: int,
    _reviewer: Annotated[str, Depends(require_admin)],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> dict[str, Any]:
    policy = await _get_policy(db, policy_id)
    interpretation = await _get_active_interpretation(db, policy_id)
    return _policy_payload(policy, interpretation)


@router.put("/policies/{policy_id}/interpretation")
async def update_interpretation(
    policy_id: int,
    body: AdminInterpretationUpdate,
    reviewer: Annotated[str, Depends(require_admin)],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> dict[str, Any]:
    policy = await _get_policy(db, policy_id)
    if policy.status != PolicyStatus.PENDING_REVIEW.value:
        raise HTTPException(status_code=409, detail="Policy is not pending review")
    interpretation = await _get_active_interpretation(db, policy_id)
    if interpretation is None:
        raise HTTPException(status_code=404, detail="Interpretation not found")

    interpretation.category = body.category
    interpretation.one_line_summary = body.one_line_summary
    interpretation.benefits = body.benefits
    interpretation.hard_requirements = body.hard_requirements
    interpretation.apply_process = body.apply_process
    interpretation.precautions = body.precautions
    interpretation.min_education_rank = (
        EDUCATION_RANK_MAP[body.min_education] if body.min_education is not None else None
    )
    interpretation.max_graduation_years = body.max_graduation_years
    interpretation.allowed_statuses = list(body.allowed_statuses)
    interpretation.min_ss_months = body.min_social_security_months
    interpretation.req_hukou = body.requires_qingdao_hukou
    interpretation.req_no_housing = body.requires_no_local_housing
    interpretation.max_age = body.max_age
    db.add(
        PolicyAuditLog(
            policy_id=policy.id,
            reviewer=reviewer,
            action="EDIT_INTERPRETATION",
            from_status=policy.status,
            to_status=policy.status,
            comment="管理员微调 AI 解读",
        )
    )
    await db.commit()
    invalidate_policy_cache()
    return _policy_payload(policy, interpretation)


@router.post("/policies/{policy_id}/retry-ai")
async def retry_ai(
    policy_id: int,
    _reviewer: Annotated[str, Depends(require_admin)],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> dict[str, Any]:
    policy = await _get_policy(db, policy_id)
    if policy.status != PolicyStatus.AI_FAILED.value:
        raise HTTPException(status_code=409, detail="Policy is not AI_FAILED")
    mark_ai_processing(policy)
    await db.commit()
    client = DeepSeekClient()
    try:
        output = await client.interpret_policy(policy.title, policy.raw_content)
        await db.execute(
            update(PolicyAIInterpretation)
            .where(
                PolicyAIInterpretation.policy_id == policy_id,
                PolicyAIInterpretation.is_active.is_(True),
            )
            .values(is_active=False)
        )
        db.add(apply_interpretation(policy, output, client.model_name))
        await db.commit()
        invalidate_policy_cache()
        return _policy_payload(policy, await _get_active_interpretation(db, policy_id))
    except Exception as exc:
        await db.rollback()
        failed_policy = await db.get(Policy, policy_id)
        if failed_policy is not None:
            mark_ai_failed(failed_policy)
            await db.commit()
        raise HTTPException(status_code=502, detail="AI retry failed") from exc


@router.get("/sources")
async def list_sources(
    _reviewer: Annotated[str, Depends(require_admin)],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> list[dict[str, Any]]:
    sources = (await db.execute(select(PolicySource).order_by(PolicySource.id))).scalars().all()
    runs = (
        (await db.execute(select(CollectorRun).order_by(CollectorRun.started_at.desc()).limit(20)))
        .scalars()
        .all()
    )
    runs_by_source: dict[int, list[CollectorRun]] = {}
    for run in runs:
        runs_by_source.setdefault(run.source_id, []).append(run)
    payload: list[dict[str, Any]] = []
    for source in sources:
        recent = runs_by_source.get(source.id, [])[:5]
        latest_status = recent[0].status if recent else "NEVER"
        if not source.is_enabled:
            health = "disabled"
        elif latest_status == "FAILED" or (source.consecutive_failures or 0) > 0:
            health = "failing"
        elif latest_status == "PARTIAL":
            health = "degraded"
        else:
            health = "healthy"
        payload.append(
            {
                "id": source.id,
                "source_key": source.source_key,
                "name": source.name,
                "base_url": source.base_url,
                "category_hint": source.category_hint,
                "is_enabled": source.is_enabled,
                "consecutive_failures": source.consecutive_failures,
                "last_success_at": _iso(source.last_success_at),
                "health": health,
                "recent_runs": [
                    {
                        "id": run.id,
                        "status": run.status,
                        "fetched_count": run.fetched_count,
                        "new_count": run.new_count,
                        "vlm_triggered_count": run.vlm_triggered_count,
                        "duration_ms": run.duration_ms,
                        "error_message": run.error_message,
                        "started_at": _iso(run.started_at),
                    }
                    for run in recent
                ],
            }
        )
    return payload


@router.post("/policies/{policy_id}/review")
async def review_policy(
    policy_id: int,
    body: ReviewDecision,
    reviewer: Annotated[str, Depends(require_admin)],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> dict[str, str | int]:
    policy = await _get_policy(db, policy_id)
    if policy.status != PolicyStatus.PENDING_REVIEW.value:
        raise HTTPException(status_code=409, detail="Policy is not pending review")
    if body.decision == "APPROVE":
        interpretation = await _get_active_interpretation(db, policy_id)
        if interpretation is None:
            raise HTTPException(
                status_code=409, detail="Interpretation is required before approval"
            )
    from_status = policy.status
    to_status = (
        PolicyStatus.PUBLISHED.value if body.decision == "APPROVE" else PolicyStatus.REJECTED.value
    )
    policy.status = to_status
    if body.decision == "APPROVE":
        assert interpretation is not None
        policy.published_at = datetime.now()
        await enqueue_policy_notifications(db, policy.id, interpretation.category)
    db.add(
        PolicyAuditLog(
            policy_id=policy.id,
            reviewer=reviewer,
            action=body.decision,
            from_status=from_status,
            to_status=to_status,
            comment=body.comment,
        )
    )
    await db.commit()
    invalidate_policy_cache()
    return {"policy_id": policy.id, "status": to_status}


@router.post("/policies/{policy_id}/unpublish")
async def unpublish_policy(
    policy_id: int,
    body: UnpublishRequest,
    reviewer: Annotated[str, Depends(require_admin)],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> dict[str, str | int]:
    policy = await _get_policy(db, policy_id)
    if policy.status != PolicyStatus.PUBLISHED.value:
        raise HTTPException(status_code=409, detail="Policy is not published")
    from_status = policy.status
    to_status = PolicyStatus.PENDING_REVIEW.value
    policy.status = to_status
    policy.published_at = None
    db.add(
        PolicyAuditLog(
            policy_id=policy.id,
            reviewer=reviewer,
            action="UNPUBLISH",
            from_status=from_status,
            to_status=to_status,
            comment=body.comment,
        )
    )
    await db.commit()
    invalidate_policy_cache()
    return {"policy_id": policy.id, "status": to_status}


@router.post("/policies/{policy_id}/reject-older-batches")
async def reject_older_batches(
    policy_id: int,
    reviewer: Annotated[str, Depends(require_admin)],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> dict[str, Any]:
    policy = await _get_policy(db, policy_id)
    if policy.status != PolicyStatus.PENDING_REVIEW.value:
        raise HTTPException(status_code=409, detail="Policy is not pending review")
    _series_title, series_key, batch_label = extract_policy_series(policy.title)
    selected_batch = extract_batch_number(batch_label)
    if batch_label is None or selected_batch is None:
        raise HTTPException(status_code=409, detail="Policy is not a batch policy")
    pending = (
        (await db.execute(select(Policy).where(Policy.status == PolicyStatus.PENDING_REVIEW.value)))
        .scalars()
        .all()
    )
    rejected_ids: list[int] = []
    for candidate in pending:
        if candidate.id == policy_id:
            continue
        _candidate_title, candidate_key, candidate_label = extract_policy_series(candidate.title)
        candidate_number = extract_batch_number(candidate_label)
        if (
            candidate_key == series_key
            and candidate_label is not None
            and candidate_number is not None
            and candidate_number < selected_batch
        ):
            candidate.status = PolicyStatus.REJECTED.value
            rejected_ids.append(candidate.id)
            db.add(
                PolicyAuditLog(
                    policy_id=candidate.id,
                    reviewer=reviewer,
                    action="REJECT_OLD_BATCH",
                    from_status=PolicyStatus.PENDING_REVIEW.value,
                    to_status=PolicyStatus.REJECTED.value,
                    comment=f"批量驳回旧批次：{candidate_label}（基准：{batch_label}）",
                )
            )
    await db.commit()
    return {
        "policy_id": policy_id,
        "rejected_count": len(rejected_ids),
        "rejected_ids": rejected_ids,
    }


@page_router.get("/admin", response_class=HTMLResponse)
async def admin_page(request: Request) -> HTMLResponse:
    return templates.TemplateResponse(request, "admin.html")

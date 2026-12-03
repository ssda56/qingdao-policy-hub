from __future__ import annotations

from typing import Annotated, Literal

import jwt
from fastapi import APIRouter, Depends, HTTPException, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.db.models import Policy, PolicyAuditLog, PolicyStatus
from app.db.session import get_db
from app.matching.engine import invalidate_policy_cache

router = APIRouter(prefix="/api/admin", tags=["admin"])
bearer = HTTPBearer()


def require_admin(
    credentials: Annotated[HTTPAuthorizationCredentials, Depends(bearer)],
) -> str:
    settings = get_settings()
    try:
        payload = jwt.decode(credentials.credentials, settings.jwt_secret_key, algorithms=["HS256"])
    except jwt.PyJWTError as exc:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid token"
        ) from exc
    subject = payload.get("sub")
    if not isinstance(subject, str):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid subject")
    return subject


class ReviewDecision(BaseModel):
    decision: Literal["APPROVE", "REJECT"]
    comment: str | None = None


@router.post("/policies/{policy_id}/review")
async def review_policy(
    policy_id: int,
    body: ReviewDecision,
    reviewer: Annotated[str, Depends(require_admin)],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> dict[str, str | int]:
    policy = (await db.execute(select(Policy).where(Policy.id == policy_id))).scalar_one_or_none()
    if policy is None:
        raise HTTPException(status_code=404, detail="Policy not found")

    from_status = policy.status
    to_status = (
        PolicyStatus.PUBLISHED.value if body.decision == "APPROVE" else PolicyStatus.REJECTED.value
    )
    policy.status = to_status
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

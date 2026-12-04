from __future__ import annotations

from dataclasses import dataclass
from time import monotonic

import structlog
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.collectors.requester import PoliteRequester
from app.db.models import Policy, PolicyAuditLog, PolicyStatus
from app.extractors.multimodal import PolicyValidity, extract_policy_validity
from app.matching.engine import invalidate_policy_cache

logger = structlog.get_logger(__name__)


@dataclass(frozen=True)
class ValidityReport:
    scanned: int
    invalid: int
    expired: int
    published_expired: int
    errors: int
    duration_ms: int


def expire_policy(
    policy: Policy,
    validity: PolicyValidity,
    reviewer: str = "system",
) -> PolicyAuditLog:
    from_status = policy.status
    policy.status = PolicyStatus.EXPIRED.value
    detail = f"{validity.field or '官网元数据'}：{validity.value or '失效'}"
    return PolicyAuditLog(
        policy_id=policy.id,
        reviewer=reviewer,
        action="AUTO_EXPIRE",
        from_status=from_status,
        to_status=PolicyStatus.EXPIRED.value,
        comment=f"官网标注失效，自动过期（{detail}）"[:1000],
    )


async def check_existing_policies(
    session: AsyncSession,
    requester: PoliteRequester,
    statuses: tuple[str, ...] = (
        PolicyStatus.PENDING_REVIEW.value,
        PolicyStatus.PUBLISHED.value,
    ),
) -> ValidityReport:
    started = monotonic()
    scanned = 0
    invalid = 0
    expired = 0
    published_expired = 0
    errors = 0
    policies = (
        (
            await session.execute(
                select(Policy).where(Policy.status.in_(list(statuses))).order_by(Policy.id)
            )
        )
        .scalars()
        .all()
    )
    for policy in policies:
        scanned += 1
        try:
            html = await requester.fetch_text(policy.original_url)
        except Exception as exc:
            errors += 1
            logger.warning(
                "validity_fetch_failed",
                policy_id=policy.id,
                error=type(exc).__name__,
            )
            continue
        validity = extract_policy_validity(html, policy.title)
        if not validity.is_invalid:
            continue
        invalid += 1
        from_status = policy.status
        audit = expire_policy(policy, validity)
        session.add(audit)
        try:
            await session.commit()
        except Exception as exc:
            await session.rollback()
            errors += 1
            logger.warning(
                "validity_expire_commit_failed",
                policy_id=policy.id,
                error=type(exc).__name__,
            )
            continue
        expired += 1
        if from_status == PolicyStatus.PUBLISHED.value:
            published_expired += 1
        invalidate_policy_cache()
        logger.info(
            "policy_auto_expired",
            policy_id=policy.id,
            from_status=from_status,
            field=validity.field,
            value=validity.value,
        )
    return ValidityReport(
        scanned=scanned,
        invalid=invalid,
        expired=expired,
        published_expired=published_expired,
        errors=errors,
        duration_ms=int((monotonic() - started) * 1000),
    )

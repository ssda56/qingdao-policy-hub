from __future__ import annotations

import asyncio
from dataclasses import asdict, dataclass
from datetime import datetime, time
from time import monotonic

import structlog
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.ai.clients import DeepSeekClient
from app.ai.schemas import EDUCATION_RANK_MAP, DeepSeekPolicyOutput
from app.collectors.engine import CollectionReport, PolicyCollector
from app.core.config import get_settings
from app.db.models import Policy, PolicyAIInterpretation, PolicySource, PolicyStatus
from app.db.session import AsyncSessionLocal

logger = structlog.get_logger(__name__)


@dataclass(frozen=True)
class PipelineReport:
    collected: int
    updated: int
    skipped: int
    vlm_triggered: int
    processed: int
    pending_review: int
    expired: int
    failed: int
    elapsed_ms: int


def build_interpretation(
    policy_id: int,
    output: DeepSeekPolicyOutput,
    model_name: str,
) -> PolicyAIInterpretation:
    """Map validated AI output into the persistence model without publishing it."""
    rules = output.matching_rules
    sections = output.interpretation
    return PolicyAIInterpretation(
        policy_id=policy_id,
        is_active=True,
        model_name=model_name,
        prompt_version="v1",
        category=output.policy_category,
        one_line_summary=sections.one_line_summary,
        benefits=sections.benefits,
        hard_requirements=sections.hard_requirements,
        apply_process=sections.apply_process,
        precautions=sections.precautions,
        min_education_rank=(
            EDUCATION_RANK_MAP[rules.min_education] if rules.min_education is not None else None
        ),
        max_graduation_years=rules.max_graduation_years,
        allowed_statuses=list(rules.allowed_statuses),
        min_ss_months=rules.min_social_security_months,
        req_hukou=rules.requires_qingdao_hukou,
        req_no_housing=rules.requires_no_local_housing,
        max_age=rules.max_age,
        confidence_score=output.confidence_score,
    )


def mark_ai_processing(policy: Policy) -> None:
    policy.status = PolicyStatus.AI_PROCESSING.value


def mark_ai_failed(policy: Policy) -> None:
    policy.status = PolicyStatus.AI_FAILED.value


def apply_interpretation(
    policy: Policy,
    output: DeepSeekPolicyOutput,
    model_name: str,
) -> PolicyAIInterpretation:
    if output.deadline_date is not None:
        policy.deadline_at = datetime.combine(output.deadline_date, time.max)
    if policy.deadline_at is not None and policy.deadline_at < datetime.now():
        policy.status = PolicyStatus.EXPIRED.value
    else:
        policy.status = PolicyStatus.PENDING_REVIEW.value
    return build_interpretation(policy.id, output, model_name)


class PipelineRunner:
    """Collector + bounded-concurrent DeepSeek interpreter; never publishes automatically."""

    def __init__(
        self,
        session: AsyncSession,
        collector: PolicyCollector,
        deepseek: DeepSeekClient,
    ) -> None:
        self._session = session
        self._collector = collector
        self._deepseek = deepseek
        self._max_ai_concurrency = max(1, get_settings().pipeline_ai_concurrency)

    async def _mark_failed(self, policy_id: int) -> None:
        try:
            async with AsyncSessionLocal() as db:
                policy = await db.get(Policy, policy_id)
                if policy is not None:
                    mark_ai_failed(policy)
                    await db.commit()
        except Exception as exc:
            logger.warning(
                "policy_ai_failed_status_write_failed",
                policy_id=policy_id,
                error=type(exc).__name__,
            )

    async def _process_one(
        self,
        policy_id: int,
        semaphore: asyncio.Semaphore,
    ) -> tuple[int, str]:
        async with semaphore:
            try:
                async with AsyncSessionLocal() as db:
                    policy = await db.get(Policy, policy_id)
                    if policy is None:
                        return policy_id, "SKIPPED"
                    mark_ai_processing(policy)
                    await db.commit()
                    output = await self._deepseek.interpret_policy(
                        policy.title,
                        policy.raw_content,
                    )
                    await db.execute(
                        update(PolicyAIInterpretation)
                        .where(
                            PolicyAIInterpretation.policy_id == policy_id,
                            PolicyAIInterpretation.is_active.is_(True),
                        )
                        .values(is_active=False)
                    )
                    db.add(apply_interpretation(policy, output, self._deepseek.model_name))
                    await db.commit()
                    return policy_id, PolicyStatus.PENDING_REVIEW.value
            except Exception as exc:
                logger.warning(
                    "policy_interpretation_failed",
                    policy_id=policy_id,
                    error=type(exc).__name__,
                )
                await self._mark_failed(policy_id)
                return policy_id, PolicyStatus.AI_FAILED.value

    async def run(
        self,
        limit: int,
        per_source_limit: int | None = None,
        source_key: str | None = None,
        max_pages: int | None = None,
    ) -> tuple[CollectionReport, PipelineReport]:
        started = monotonic()
        collection = await self._collector.collect(
            limit,
            per_source_limit=per_source_limit,
            source_key=source_key,
            max_pages=max_pages,
        )
        candidate_stmt = (
            select(Policy.id)
            .where(
                Policy.status.in_(
                    [
                        PolicyStatus.DISCOVERED.value,
                        PolicyStatus.AI_PROCESSING.value,
                        PolicyStatus.AI_FAILED.value,
                    ]
                )
            )
            .order_by(Policy.id)
            .limit(limit)
        )
        if source_key:
            candidate_stmt = candidate_stmt.join(
                PolicySource,
                PolicySource.id == Policy.source_id,
            ).where(PolicySource.source_key == source_key)
        policy_ids = list((await self._session.execute(candidate_stmt)).scalars().all())
        total = len(policy_ids)
        semaphore = asyncio.Semaphore(self._max_ai_concurrency)
        tasks = [
            asyncio.create_task(self._process_one(policy_id, semaphore)) for policy_id in policy_ids
        ]
        pending_review = 0
        expired = 0
        failed = 0
        for completed, future in enumerate(asyncio.as_completed(tasks), start=1):
            policy_id, result_status = await future
            if result_status == PolicyStatus.PENDING_REVIEW.value:
                pending_review += 1
            elif result_status == PolicyStatus.EXPIRED.value:
                expired += 1
            elif result_status == PolicyStatus.AI_FAILED.value:
                failed += 1
            logger.info(
                "policy_ai_progress",
                progress=f"[{completed}/{total}]",
                policy_id=policy_id,
                status=result_status,
            )
        elapsed_ms = int((monotonic() - started) * 1000)
        report = PipelineReport(
            collected=collection.created_count,
            updated=collection.updated_count,
            skipped=collection.skipped_count,
            vlm_triggered=collection.vlm_triggered_count,
            processed=len(policy_ids),
            pending_review=pending_review,
            expired=expired,
            failed=failed,
            elapsed_ms=elapsed_ms,
        )
        logger.info("pipeline_finished", **asdict(report))
        return collection, report

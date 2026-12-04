from __future__ import annotations

from dataclasses import asdict, dataclass
from time import monotonic

import structlog
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.ai.clients import DeepSeekClient
from app.ai.schemas import EDUCATION_RANK_MAP, DeepSeekPolicyOutput
from app.collectors.engine import CollectionReport, PolicyCollector
from app.db.models import Policy, PolicyAIInterpretation, PolicyStatus

logger = structlog.get_logger(__name__)


@dataclass(frozen=True)
class PipelineReport:
    collected: int
    updated: int
    skipped: int
    processed: int
    pending_review: int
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
    policy.status = PolicyStatus.PENDING_REVIEW.value
    return build_interpretation(policy.id, output, model_name)


class PipelineRunner:
    """Offline collector + DeepSeek interpreter; never transitions a policy to PUBLISHED."""

    def __init__(
        self,
        session: AsyncSession,
        collector: PolicyCollector,
        deepseek: DeepSeekClient,
    ) -> None:
        self._session = session
        self._collector = collector
        self._deepseek = deepseek

    async def run(self, limit: int) -> tuple[CollectionReport, PipelineReport]:
        started = monotonic()
        collection = await self._collector.collect(limit)
        policies = (
            (
                await self._session.execute(
                    select(Policy)
                    .where(
                        Policy.status.in_(
                            [PolicyStatus.DISCOVERED.value, PolicyStatus.AI_FAILED.value]
                        )
                    )
                    .order_by(Policy.id)
                    .limit(limit)
                )
            )
            .scalars()
            .all()
        )
        pending_review = 0
        failed = 0
        for policy in policies:
            policy_id = policy.id
            mark_ai_processing(policy)
            await self._session.commit()
            try:
                output = await self._deepseek.interpret_policy(
                    policy.title,
                    policy.raw_content,
                )
                await self._session.execute(
                    update(PolicyAIInterpretation)
                    .where(
                        PolicyAIInterpretation.policy_id == policy_id,
                        PolicyAIInterpretation.is_active.is_(True),
                    )
                    .values(is_active=False)
                )
                self._session.add(apply_interpretation(policy, output, self._deepseek.model_name))
                await self._session.commit()
                pending_review += 1
            except Exception as exc:
                await self._session.rollback()
                failed_policy = await self._session.get(Policy, policy_id)
                if failed_policy is not None:
                    mark_ai_failed(failed_policy)
                    await self._session.commit()
                failed += 1
                logger.warning(
                    "policy_interpretation_failed",
                    policy_id=policy_id,
                    error=type(exc).__name__,
                )
        elapsed_ms = int((monotonic() - started) * 1000)
        report = PipelineReport(
            collected=collection.created_count,
            updated=collection.updated_count,
            skipped=collection.skipped_count,
            processed=len(policies),
            pending_review=pending_review,
            failed=failed,
            elapsed_ms=elapsed_ms,
        )
        logger.info("pipeline_finished", **asdict(report))
        return collection, report

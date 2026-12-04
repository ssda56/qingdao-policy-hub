from __future__ import annotations

from datetime import date, timedelta

from app.ai.schemas import DeepSeekPolicyOutput
from app.db.models import Policy, PolicyStatus
from app.pipeline import (
    apply_interpretation,
    build_interpretation,
    mark_ai_failed,
    mark_ai_processing,
)

PAYLOAD = {
    "is_valid_youth_policy": True,
    "policy_category": "rental_housing",
    "interpretation": {
        "one_line_summary": "青年人才可申请租赁型人才住房。",
        "benefits": "租金优惠。",
        "hard_requirements": ["在青就业"],
        "apply_process": "线上提交申请。",
        "precautions": ["按批次申请"],
    },
    "matching_rules": {
        "min_education": "bachelor",
        "max_graduation_years": 5,
        "allowed_statuses": ["employed"],
        "min_social_security_months": 3,
        "requires_qingdao_hukou": False,
        "requires_no_local_housing": True,
        "max_age": 35,
    },
    "confidence_score": 0.88,
}


def _output() -> DeepSeekPolicyOutput:
    return DeepSeekPolicyOutput.model_validate(PAYLOAD)


def test_ai_processing_and_failed_transitions_are_explicit() -> None:
    policy = Policy(id=1, title="t", raw_content="c", status=PolicyStatus.DISCOVERED.value)
    mark_ai_processing(policy)
    assert policy.status == PolicyStatus.AI_PROCESSING.value
    mark_ai_failed(policy)
    assert policy.status == PolicyStatus.AI_FAILED.value


def test_validated_output_moves_policy_to_pending_review_only() -> None:
    policy = Policy(id=2, title="t", raw_content="c", status=PolicyStatus.AI_PROCESSING.value)
    interpretation = apply_interpretation(policy, _output(), "deepseek-v4.1-flash-1017")
    assert policy.status == PolicyStatus.PENDING_REVIEW.value
    assert policy.status != PolicyStatus.PUBLISHED.value
    assert interpretation.policy_id == 2
    assert interpretation.min_education_rank == 2
    assert interpretation.allowed_statuses == ["employed"]
    assert interpretation.req_no_housing is True


def test_interpretation_maps_five_sections_and_matching_rules() -> None:
    interpretation = build_interpretation(3, _output(), "test-model")
    assert interpretation.one_line_summary.startswith("青年人才")
    assert interpretation.hard_requirements == ["在青就业"]
    assert interpretation.min_ss_months == 3
    assert interpretation.req_hukou is False
    assert interpretation.max_age == 35
    assert interpretation.confidence_score == 0.88


def test_deadline_date_is_persisted_and_past_deadline_expires() -> None:
    policy = Policy(
        id=4,
        title="t",
        raw_content="c",
        status=PolicyStatus.AI_PROCESSING.value,
    )
    payload = {
        **PAYLOAD,
        "deadline_date": (date.today() - timedelta(days=1)).isoformat(),
    }
    output = DeepSeekPolicyOutput.model_validate(payload)
    apply_interpretation(policy, output, "test-model")
    assert policy.status == PolicyStatus.EXPIRED.value
    assert policy.deadline_at is not None
    assert policy.deadline_at.date() == date.today() - timedelta(days=1)


def test_future_deadline_date_stays_pending() -> None:
    policy = Policy(
        id=5,
        title="t",
        raw_content="c",
        status=PolicyStatus.AI_PROCESSING.value,
    )
    payload = {
        **PAYLOAD,
        "deadline_date": (date.today() + timedelta(days=1)).isoformat(),
    }
    output = DeepSeekPolicyOutput.model_validate(payload)
    apply_interpretation(policy, output, "test-model")
    assert policy.status == PolicyStatus.PENDING_REVIEW.value

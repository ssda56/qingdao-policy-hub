from __future__ import annotations

from datetime import datetime, timedelta
from types import SimpleNamespace
from typing import Any
from unittest.mock import Mock

import bcrypt
import jwt
import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

from app.api.admin import routes as admin_routes
from app.api.public import routes as public_routes
from app.db.models import (
    EmailDispatchLog,
    EmailSubscription,
    Policy,
    PolicyAIInterpretation,
    PolicyAuditLog,
    PolicyStatus,
)
from app.main import app
from app.matching.engine import QuestionnaireInput, published_policy_cache


class FakeResult:
    def __init__(self, scalar: Any = None, rows: list[Any] | None = None) -> None:
        self._scalar = scalar
        self._rows = rows or []

    def scalar_one_or_none(self) -> Any:
        return self._scalar

    def scalars(self) -> FakeResult:
        return self

    def all(self) -> list[Any]:
        return self._rows

    def first(self) -> Any:
        return self._rows[0] if self._rows else self._scalar


class FakeSession:
    def __init__(self, results: list[FakeResult], get_policy: Policy | None = None) -> None:
        self.results = results
        self.get_policy = get_policy
        self.added: list[Any] = []
        self.commits = 0
        self.rollbacks = 0

    async def execute(self, statement: Any) -> FakeResult:
        return self.results.pop(0)

    async def get(self, model: Any, policy_id: int) -> Policy | None:
        return self.get_policy

    def add(self, obj: Any) -> None:
        self.added.append(obj)

    async def commit(self) -> None:
        self.commits += 1

    async def rollback(self) -> None:
        self.rollbacks += 1


def _policy(status: str = PolicyStatus.PENDING_REVIEW.value) -> Policy:
    return Policy(
        id=7,
        source_id=1,
        title="青岛市青年人才住房政策",
        original_url="https://example.gov.cn/policy/7",
        content_type="TEXT",
        media_urls=[],
        raw_content="政策正文",
        content_hash="a" * 64,
        status=status,
        published_at=None,
        deadline_at=datetime.now() + timedelta(days=30),
    )


def _interpretation(policy_id: int = 7) -> PolicyAIInterpretation:
    return PolicyAIInterpretation(
        id=11,
        policy_id=policy_id,
        is_active=True,
        model_name="deepseek-v4.1-flash-1017",
        prompt_version="v1",
        category="rental_housing",
        one_line_summary="青年人才可以申请租赁型人才住房。",
        benefits="租金优惠。",
        hard_requirements=["在青就业"],
        apply_process="线上申请。",
        precautions=["按批次申请"],
        min_education_rank=2,
        max_graduation_years=5,
        allowed_statuses=["employed"],
        min_ss_months=3,
        req_hukou=False,
        req_no_housing=True,
        max_age=35,
        confidence_score=0.9,
    )


def _admin_settings() -> SimpleNamespace:
    password_hash = bcrypt.hashpw(b"test-password", bcrypt.gensalt()).decode("utf-8")
    return SimpleNamespace(
        admin_username="admin",
        admin_password_hash=password_hash,
        jwt_secret_key="test-jwt-secret-that-is-32-bytes!",
        jwt_expire_minutes=60,
    )


def test_login_and_protected_endpoint(monkeypatch: pytest.MonkeyPatch) -> None:
    settings = _admin_settings()
    monkeypatch.setattr(admin_routes, "get_settings", lambda: settings)
    client = TestClient(app)
    response = client.post(
        "/api/admin/login",
        json={"username": "admin", "password": "test-password"},
    )
    assert response.status_code == 200
    token = response.json()["access_token"]
    payload = jwt.decode(token, settings.jwt_secret_key, algorithms=["HS256"])
    assert payload["sub"] == "admin"

    bad = client.post(
        "/api/admin/login",
        json={"username": "admin", "password": "wrong-password"},
    )
    assert bad.status_code == 401
    assert client.get("/api/admin/policies").status_code == 401
    assert client.post("/api/admin/policies/7/unpublish", json={}).status_code == 401
    assert client.post("/api/admin/policies/7/reject-older-batches").status_code == 401


def test_admin_page_is_served() -> None:
    response = TestClient(app).get("/admin")
    assert response.status_code == 200
    assert "管理员登录" in response.text
    assert "撤销发布" in response.text
    assert "批量驳回同系列旧批次" in response.text


def test_public_questionnaire_page_is_served() -> None:
    response = TestClient(app).get("/")
    assert response.status_code == 200
    assert "立即匹配符合条件的政策" in response.text


@pytest.mark.asyncio
async def test_update_tags_then_approve_writes_audit_and_invalidates_cache(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    policy = _policy()
    interpretation = _interpretation()
    session = FakeSession([FakeResult(scalar=policy), FakeResult(scalar=interpretation)])
    cache_mock = Mock()
    monkeypatch.setattr(admin_routes, "invalidate_policy_cache", cache_mock)
    body = admin_routes.AdminInterpretationUpdate(
        category="housing_subsidy",
        one_line_summary="更新后的政策摘要。",
        benefits="更新后的福利。",
        hard_requirements=["本科及以上"],
        apply_process="更新后的办理流程。",
        precautions=["更新后的注意事项"],
        min_education="bachelor",
        max_graduation_years=3,
        allowed_statuses=["employed", "entrepreneur"],
        min_social_security_months=6,
        requires_qingdao_hukou=True,
        requires_no_local_housing=True,
        max_age=30,
    )
    updated = await admin_routes.update_interpretation(7, body, "admin", session)  # type: ignore[arg-type]
    assert updated["interpretation"]["category"] == "housing_subsidy"
    assert interpretation.min_education_rank == 2
    assert interpretation.max_graduation_years == 3
    assert interpretation.allowed_statuses == ["employed", "entrepreneur"]
    assert interpretation.req_hukou is True
    assert any(getattr(item, "action", None) == "EDIT_INTERPRETATION" for item in session.added)

    cache_mock.reset_mock()
    review_session = FakeSession(
        [
            FakeResult(scalar=policy),
            FakeResult(scalar=interpretation),
            FakeResult(rows=[]),
            FakeResult(rows=[]),
        ]
    )
    result = await admin_routes.review_policy(
        7,
        admin_routes.ReviewDecision(decision="APPROVE", comment="内容核对无误"),
        "admin",
        review_session,  # type: ignore[arg-type]
    )
    assert result["status"] == PolicyStatus.PUBLISHED.value
    assert policy.published_at is not None
    audit = next(item for item in review_session.added if isinstance(item, PolicyAuditLog))
    assert audit.action == "APPROVE"
    assert audit.from_status == PolicyStatus.PENDING_REVIEW.value
    assert audit.to_status == PolicyStatus.PUBLISHED.value
    assert audit.comment == "内容核对无误"
    cache_mock.assert_called_once()


@pytest.mark.asyncio
async def test_public_match_returns_published_dates_and_interpretation() -> None:
    policy = _policy(status=PolicyStatus.PUBLISHED.value)
    policy.published_at = datetime(2026, 12, 1, 9, 0, 0)
    interpretation = _interpretation()
    session = FakeSession([FakeResult(rows=[(policy, interpretation)])])
    published_policy_cache.clear()
    user = QuestionnaireInput(
        education="bachelor",
        graduation_years=1,
        employment_status="employed",
        social_security_months=6,
        has_qingdao_hukou=True,
        has_no_local_housing=True,
        age=24,
        categories=["rental_housing"],
    )
    result = await public_routes.match_policies(user, session)  # type: ignore[arg-type]
    assert result["total"] == 1
    item = result["items"][0]
    assert item["title"] == policy.title
    assert item["published_at"] == policy.published_at
    assert item["deadline_at"] == policy.deadline_at
    assert item["one_line_summary"]
    assert item["original_url"] == policy.original_url


@pytest.mark.asyncio
async def test_unpublish_published_policy_writes_audit_and_clears_cache() -> None:
    policy = _policy(status=PolicyStatus.PUBLISHED.value)
    policy.published_at = datetime(2026, 12, 1, 9, 0, 0)
    session = FakeSession([FakeResult(scalar=policy)])
    published_policy_cache[public_routes.CACHE_KEY] = []  # type: ignore[index]
    result = await admin_routes.unpublish_policy(
        7,
        admin_routes.UnpublishRequest(comment="政策已过适用期，撤回重审"),
        "admin",
        session,  # type: ignore[arg-type]
    )
    assert result == {"policy_id": 7, "status": PolicyStatus.PENDING_REVIEW.value}
    assert policy.status == PolicyStatus.PENDING_REVIEW.value
    assert policy.published_at is None
    assert session.commits == 1
    audit = next(item for item in session.added if isinstance(item, PolicyAuditLog))
    assert audit.action == "UNPUBLISH"
    assert audit.from_status == PolicyStatus.PUBLISHED.value
    assert audit.to_status == PolicyStatus.PENDING_REVIEW.value
    assert audit.comment == "政策已过适用期，撤回重审"
    assert published_policy_cache.get(public_routes.CACHE_KEY) is None

    public_session = FakeSession([FakeResult(rows=[])])
    user = QuestionnaireInput(
        education="bachelor",
        graduation_years=1,
        employment_status="employed",
        social_security_months=6,
        has_qingdao_hukou=True,
        has_no_local_housing=True,
        age=24,
        categories=["rental_housing"],
    )
    public_result = await public_routes.match_policies(user, public_session)  # type: ignore[arg-type]
    assert public_result == {"total": 0, "items": []}


@pytest.mark.asyncio
async def test_unpublish_rejects_non_published_policy() -> None:
    policy = _policy(status=PolicyStatus.PENDING_REVIEW.value)
    session = FakeSession([FakeResult(scalar=policy)])
    with pytest.raises(HTTPException) as exc_info:
        await admin_routes.unpublish_policy(
            7,
            admin_routes.UnpublishRequest(comment=None),
            "admin",
            session,  # type: ignore[arg-type]
        )
    assert exc_info.value.status_code == 409
    assert session.commits == 0
    assert not session.added


@pytest.mark.asyncio
async def test_admin_list_contains_series_metadata() -> None:
    policy = _policy()
    policy.title = "青岛市青年人才住房政策（2026年第四十五批）"
    interpretation = _interpretation()
    session = FakeSession([FakeResult(rows=[(policy, interpretation)])])
    rows = await admin_routes.list_policies("admin", session)  # type: ignore[arg-type]
    assert rows[0]["series_key"]
    assert rows[0]["batch_label"] == "2026年第四十五批"


@pytest.mark.asyncio
async def test_reject_older_batches_rejects_only_older_and_writes_audit() -> None:
    selected = _policy()
    selected.id = 20
    selected.title = "青岛市青年人才住房政策（2026年第四十五批）"
    older = _policy()
    older.id = 10
    older.title = "青岛市青年人才住房政策（2026年第四十四批）"
    newer = _policy()
    newer.id = 30
    newer.title = "青岛市青年人才住房政策（2026年第四十六批）"
    unrelated = _policy()
    unrelated.id = 40
    unrelated.title = "青岛市创业担保贷款政策（第2批）"
    session = FakeSession(
        [
            FakeResult(scalar=selected),
            FakeResult(rows=[selected, older, newer, unrelated]),
        ]
    )
    result = await admin_routes.reject_older_batches(20, "admin", session)  # type: ignore[arg-type]
    assert result == {"policy_id": 20, "rejected_count": 1, "rejected_ids": [10]}
    assert older.status == PolicyStatus.REJECTED.value
    assert newer.status == PolicyStatus.PENDING_REVIEW.value
    assert unrelated.status == PolicyStatus.PENDING_REVIEW.value
    audit = next(item for item in session.added if isinstance(item, PolicyAuditLog))
    assert audit.policy_id == 10
    assert audit.action == "REJECT_OLD_BATCH"
    assert audit.from_status == PolicyStatus.PENDING_REVIEW.value
    assert audit.to_status == PolicyStatus.REJECTED.value
    assert "2026年第四十四批" in (audit.comment or "")


@pytest.mark.asyncio
async def test_approval_enqueues_matching_active_subscriptions_once() -> None:
    policy = _policy()
    interpretation = _interpretation()
    all_sub = EmailSubscription(
        id=1,
        email="all@example.com",
        categories=[],
        unsubscribe_token="a" * 64,
        is_active=True,
    )
    matching_sub = EmailSubscription(
        id=2,
        email="housing@example.com",
        categories=["rental_housing"],
        unsubscribe_token="b" * 64,
        is_active=True,
    )
    other_sub = EmailSubscription(
        id=3,
        email="jobs@example.com",
        categories=["employment"],
        unsubscribe_token="c" * 64,
        is_active=True,
    )
    session = FakeSession(
        [
            FakeResult(scalar=policy),
            FakeResult(scalar=interpretation),
            FakeResult(rows=[all_sub, matching_sub, other_sub]),
            FakeResult(rows=[2]),
        ]
    )
    result = await admin_routes.review_policy(
        7,
        admin_routes.ReviewDecision(decision="APPROVE", comment=None),
        "admin",
        session,  # type: ignore[arg-type]
    )
    assert result["status"] == PolicyStatus.PUBLISHED.value
    dispatches = [item for item in session.added if isinstance(item, EmailDispatchLog)]
    assert len(dispatches) == 1
    assert dispatches[0].policy_id == 7
    assert dispatches[0].subscription_id == 1
    assert dispatches[0].status == "PENDING"

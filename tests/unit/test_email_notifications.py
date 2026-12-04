from __future__ import annotations

from typing import Any

import pytest

from app.db.models import EmailDispatchLog, EmailSubscription, Policy, PolicyAIInterpretation
from app.notifiers import email_notifier
from app.notifiers.email_notifier import (
    MAX_NOTIFY_ATTEMPTS,
    dispatch_pending_emails,
    render_policy_email,
)
from app.notifiers.subscriptions import subscribe_email, unsubscribe_email


class _FakeResult:
    def __init__(self, scalar: Any = None, rows: list[Any] | None = None) -> None:
        self._scalar = scalar
        self._rows = rows or []

    def scalar_one_or_none(self) -> Any:
        return self._scalar

    def scalars(self) -> _FakeResult:
        return self

    def all(self) -> list[Any]:
        return self._rows

    def first(self) -> Any:
        return self._rows[0] if self._rows else self._scalar


class _FakeSession:
    def __init__(
        self,
        results: list[_FakeResult],
        policy: Policy | None = None,
        subscription: EmailSubscription | None = None,
    ) -> None:
        self.results = results
        self.policy = policy
        self.subscription = subscription
        self.added: list[Any] = []
        self.commits = 0

    async def execute(self, statement: Any) -> _FakeResult:
        return self.results.pop(0)

    async def get(self, model: Any, ident: int) -> Any:
        return self.policy if model is Policy else self.subscription

    def add(self, obj: Any) -> None:
        self.added.append(obj)

    async def commit(self) -> None:
        self.commits += 1

    async def rollback(self) -> None:
        return None


@pytest.mark.asyncio
async def test_subscribe_is_idempotent_and_reactivates() -> None:
    existing = EmailSubscription(
        id=4,
        email="user@example.com",
        categories=["employment"],
        unsubscribe_token="a" * 64,
        is_active=False,
    )
    session = _FakeSession([_FakeResult(scalar=existing)])
    result = await subscribe_email(session, " USER@example.com ", ["rental_housing"])
    assert result.email == "user@example.com"
    assert result.categories == ["rental_housing"]
    assert result.is_active is True
    assert session.commits == 1


@pytest.mark.asyncio
async def test_unsubscribe_deactivates_valid_token_only() -> None:
    subscription = EmailSubscription(
        id=4,
        email="user@example.com",
        categories=[],
        unsubscribe_token="b" * 64,
        is_active=True,
    )
    session = _FakeSession([_FakeResult(scalar=subscription)])
    result = await unsubscribe_email(session, "b" * 64)
    assert result is subscription
    assert subscription.is_active is False
    assert session.commits == 1

    invalid_session = _FakeSession([_FakeResult(scalar=None)])
    assert await unsubscribe_email(invalid_session, "missing") is None


def test_render_policy_email_contains_sections_and_unsubscribe_link() -> None:
    policy = Policy(id=1, title="青岛市青年人才住房政策", original_url="https://example.gov.cn/1")
    interpretation = PolicyAIInterpretation(
        id=2,
        policy_id=1,
        is_active=True,
        model_name="test",
        prompt_version="v1",
        category="rental_housing",
        one_line_summary="青年人才可申请租赁型人才住房。",
        benefits="租金优惠。",
        hard_requirements=["在青就业"],
        apply_process="线上申请。",
        precautions=["按批次申请"],
        min_ss_months=0,
        req_hukou=False,
        req_no_housing=True,
    )
    html_body, text_body = render_policy_email(
        policy,
        interpretation,
        "https://example.com/unsubscribe?token=abc",
    )
    assert "青岛市青年人才住房政策" in html_body
    assert "在青就业" in html_body
    assert "https://example.gov.cn/1" in html_body
    assert "https://example.com/unsubscribe?token=abc" in html_body
    assert "线上申请" in text_body


@pytest.mark.asyncio
async def test_dispatch_retry_limit_marks_failed(monkeypatch: pytest.MonkeyPatch) -> None:
    policy = Policy(id=1, title="政策", original_url="https://example.gov.cn/1")
    subscription = EmailSubscription(
        id=2,
        email="user@example.com",
        categories=[],
        unsubscribe_token="c" * 64,
        is_active=True,
    )
    interpretation = PolicyAIInterpretation(
        id=3,
        policy_id=1,
        is_active=True,
        model_name="test",
        prompt_version="v1",
        category="employment",
        one_line_summary="政策摘要",
        benefits="福利",
        hard_requirements=["门槛"],
        apply_process="流程",
        precautions=[],
        min_ss_months=0,
        req_hukou=False,
        req_no_housing=False,
    )
    log = EmailDispatchLog(
        id=4,
        policy_id=1,
        subscription_id=2,
        status="PENDING",
        attempts=MAX_NOTIFY_ATTEMPTS - 1,
    )
    session = _FakeSession(
        [_FakeResult(rows=[log]), _FakeResult(scalar=interpretation)],
        policy=policy,
        subscription=subscription,
    )

    async def fail_send(*args: Any, **kwargs: Any) -> None:
        raise RuntimeError("smtp unavailable")

    monkeypatch.setattr(email_notifier, "send_email", fail_send)
    report = await dispatch_pending_emails(session)  # type: ignore[arg-type]
    assert report.failed == 1
    assert log.status == "FAILED"
    assert log.attempts == MAX_NOTIFY_ATTEMPTS
    assert log.next_retry_at is None


@pytest.mark.asyncio
async def test_subscribe_new_email_generates_token() -> None:
    session = _FakeSession([_FakeResult(scalar=None)])
    result = await subscribe_email(session, "new@example.com", [])
    assert result.email == "new@example.com"
    assert len(result.unsubscribe_token) == 64
    assert session.commits == 1


@pytest.mark.asyncio
async def test_dispatch_success_marks_sent(monkeypatch: pytest.MonkeyPatch) -> None:
    policy = Policy(id=1, title="政策", original_url="https://example.gov.cn/1")
    subscription = EmailSubscription(
        id=2,
        email="user@example.com",
        categories=[],
        unsubscribe_token="d" * 64,
        is_active=True,
    )
    interpretation = PolicyAIInterpretation(
        id=3,
        policy_id=1,
        is_active=True,
        model_name="test",
        prompt_version="v1",
        category="employment",
        one_line_summary="政策摘要",
        benefits="福利",
        hard_requirements=["门槛"],
        apply_process="流程",
        precautions=[],
        min_ss_months=0,
        req_hukou=False,
        req_no_housing=False,
    )
    log = EmailDispatchLog(
        id=4,
        policy_id=1,
        subscription_id=2,
        status="PENDING",
        attempts=0,
    )
    session = _FakeSession(
        [_FakeResult(rows=[log]), _FakeResult(scalar=interpretation)],
        policy=policy,
        subscription=subscription,
    )

    async def send_ok(*args: Any, **kwargs: Any) -> None:
        return None

    monkeypatch.setattr(email_notifier, "send_email", send_ok)
    report = await dispatch_pending_emails(session)  # type: ignore[arg-type]
    assert report.sent == 1
    assert log.status == "SENT"
    assert log.attempts == 1
    assert log.sent_at is not None

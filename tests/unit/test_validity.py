from __future__ import annotations

from typing import Any

import pytest

from app.collectors.validity import check_existing_policies
from app.db.models import Policy, PolicyAuditLog


class _FakeResult:
    def __init__(self, rows: list[Any]) -> None:
        self._rows = rows

    def scalars(self) -> _FakeResult:
        return self

    def all(self) -> list[Any]:
        return self._rows


class _FakeSession:
    def __init__(self, policies: list[Policy]) -> None:
        self._policies = policies
        self.added: list[Any] = []
        self.commits = 0

    async def execute(self, statement: Any) -> _FakeResult:
        return _FakeResult(self._policies)

    def add(self, obj: Any) -> None:
        self.added.append(obj)

    async def commit(self) -> None:
        self.commits += 1

    async def rollback(self) -> None:
        return None


class _InvalidRequester:
    async def fetch_text(self, url: str) -> str:
        return "<table><tr><th>时效性</th><td>已失效</td></tr></table>"


@pytest.mark.asyncio
async def test_check_existing_policies_expires_invalid_policy_and_audits() -> None:
    policy = Policy(
        id=8,
        title="青岛市青年人才补贴政策",
        original_url="https://example.gov.cn/policy/8",
        status="PUBLISHED",
    )
    session = _FakeSession([policy])
    report = await check_existing_policies(session, _InvalidRequester())  # type: ignore[arg-type]
    assert report.scanned == 1
    assert report.invalid == 1
    assert report.expired == 1
    assert report.published_expired == 1
    assert policy.status == "EXPIRED"
    audit = next(item for item in session.added if isinstance(item, PolicyAuditLog))
    assert audit.action == "AUTO_EXPIRE"
    assert audit.reviewer == "system"
    assert audit.from_status == "PUBLISHED"
    assert audit.to_status == "EXPIRED"

from __future__ import annotations

from typing import Any

from fastapi.testclient import TestClient

from app.db.models import EmailSubscription
from app.db.session import get_db
from app.main import app


class _FakeResult:
    def __init__(self, scalar: Any = None) -> None:
        self._scalar = scalar

    def scalar_one_or_none(self) -> Any:
        return self._scalar


class _FakeSession:
    def __init__(self, results: list[_FakeResult]) -> None:
        self.results = results
        self.added: list[Any] = []
        self.commits = 0

    async def execute(self, statement: Any) -> _FakeResult:
        return self.results.pop(0)

    def add(self, obj: Any) -> None:
        self.added.append(obj)

    async def commit(self) -> None:
        self.commits += 1


def test_subscribe_endpoint_and_unsubscribe_page() -> None:
    session = _FakeSession(
        [
            _FakeResult(scalar=None),
            _FakeResult(
                scalar=EmailSubscription(
                    id=1,
                    email="user@example.com",
                    categories=[],
                    unsubscribe_token="a" * 64,
                    is_active=True,
                )
            ),
        ]
    )

    async def override_db():
        yield session

    app.dependency_overrides[get_db] = override_db
    try:
        client = TestClient(app)
        subscribed = client.post(
            "/api/public/subscribe",
            json={"email": "User@Example.com", "categories": ["employment"]},
        )
        assert subscribed.status_code == 200
        assert subscribed.json()["email"] == "user@example.com"

        unsubscribe = client.get("/unsubscribe", params={"token": "a" * 64})
        assert unsubscribe.status_code == 200
        assert "退订成功" in unsubscribe.text
    finally:
        app.dependency_overrides.pop(get_db, None)

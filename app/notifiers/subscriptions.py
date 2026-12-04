from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import EmailSubscription
from app.notifiers.email_notifier import generate_unsubscribe_token


async def subscribe_email(
    session: AsyncSession,
    email: str,
    categories: list[str] | None = None,
) -> EmailSubscription:
    normalized = email.strip().lower()
    selected = list(dict.fromkeys(categories or []))
    existing = (
        await session.execute(
            select(EmailSubscription).where(EmailSubscription.email == normalized)
        )
    ).scalar_one_or_none()
    if existing is None:
        existing = EmailSubscription(
            email=normalized,
            categories=selected,
            unsubscribe_token=generate_unsubscribe_token(normalized),
            is_active=True,
        )
        session.add(existing)
    else:
        existing.categories = selected
        existing.is_active = True
        if not existing.unsubscribe_token:
            existing.unsubscribe_token = generate_unsubscribe_token(normalized)
    await session.commit()
    return existing


async def unsubscribe_email(
    session: AsyncSession,
    token: str,
) -> EmailSubscription | None:
    subscription = (
        await session.execute(
            select(EmailSubscription).where(EmailSubscription.unsubscribe_token == token)
        )
    ).scalar_one_or_none()
    if subscription is None:
        return None
    if subscription.is_active:
        subscription.is_active = False
        await session.commit()
    return subscription

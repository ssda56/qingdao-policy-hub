from __future__ import annotations

import asyncio
import hashlib
import hmac
import smtplib
from dataclasses import dataclass
from datetime import datetime, timedelta
from email.message import EmailMessage
from email.utils import formataddr
from pathlib import Path
from time import monotonic
from urllib.parse import quote

import structlog
from jinja2 import Environment, FileSystemLoader, select_autoescape
from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.db.models import (
    EmailDispatchLog,
    EmailSubscription,
    Policy,
    PolicyAIInterpretation,
)

logger = structlog.get_logger(__name__)

MAX_NOTIFY_ATTEMPTS = 5
TEMPLATE_DIR = Path(__file__).with_name("templates")
_templates = Environment(
    loader=FileSystemLoader(str(TEMPLATE_DIR)),
    autoescape=select_autoescape(["html", "xml"]),
)


def generate_unsubscribe_token(email: str) -> str:
    settings = get_settings()
    return hmac.new(
        settings.unsubscribe_secret_key.encode("utf-8"),
        email.strip().lower().encode("utf-8"),
        hashlib.sha256,
    ).hexdigest()


def build_unsubscribe_url(token: str) -> str:
    settings = get_settings()
    if settings.app_env == "production":
        base = f"https://{settings.app_domain}"
    else:
        base = f"http://127.0.0.1:{settings.app_port}"
    return f"{base}/unsubscribe?token={quote(token)}"


def render_policy_email(
    policy: Policy,
    interpretation: PolicyAIInterpretation,
    unsubscribe_url: str,
) -> tuple[str, str]:
    context = {
        "policy": policy,
        "interpretation": interpretation,
        "unsubscribe_url": unsubscribe_url,
    }
    html_body = _templates.get_template("policy_email.html").render(**context)
    text_body = _templates.get_template("policy_email.txt").render(**context)
    return html_body, text_body


async def send_email(to_email: str, subject: str, html_body: str, text_body: str) -> None:
    settings = get_settings()
    if not settings.smtp_host or not settings.smtp_user:
        raise RuntimeError("SMTP is not configured")

    def _send() -> None:
        message = EmailMessage()
        message["From"] = formataddr((settings.smtp_from_name, settings.smtp_user))
        message["To"] = to_email
        message["Subject"] = subject
        message.set_content(text_body)
        message.add_alternative(html_body, subtype="html")
        with smtplib.SMTP_SSL(settings.smtp_host, settings.smtp_port, timeout=30) as smtp:
            if settings.smtp_password:
                smtp.login(settings.smtp_user, settings.smtp_password)
            smtp.send_message(message)

    await asyncio.to_thread(_send)


async def send_test_email(to_email: str) -> None:
    html_body = (
        "<html><body><h1>青岛青年政策通</h1><p>这是一封 SMTP 配置测试邮件。</p></body></html>"
    )
    await send_email(
        to_email,
        "青岛青年政策通 · 邮件配置测试",
        html_body,
        "青岛青年政策通\n\n这是一封 SMTP 配置测试邮件。",
    )


async def enqueue_policy_notifications(
    session: AsyncSession,
    policy_id: int,
    category: str,
) -> int:
    subscriptions = (
        (
            await session.execute(
                select(EmailSubscription).where(EmailSubscription.is_active.is_(True))
            )
        )
        .scalars()
        .all()
    )
    existing = set(
        (
            await session.execute(
                select(EmailDispatchLog.subscription_id).where(
                    EmailDispatchLog.policy_id == policy_id
                )
            )
        )
        .scalars()
        .all()
    )
    queued = 0
    for subscription in subscriptions:
        if subscription.id in existing:
            continue
        if subscription.categories and category not in subscription.categories:
            continue
        session.add(
            EmailDispatchLog(
                policy_id=policy_id,
                subscription_id=subscription.id,
                status="PENDING",
                attempts=0,
            )
        )
        queued += 1
    return queued


@dataclass(frozen=True)
class DispatchReport:
    sent: int
    retried: int
    failed: int
    skipped: int
    duration_ms: int


async def _dispatch_one(session: AsyncSession, log: EmailDispatchLog) -> str:
    if log.attempts >= MAX_NOTIFY_ATTEMPTS:
        log.status = "FAILED"
        return "FAILED"
    policy = await session.get(Policy, log.policy_id)
    subscription = await session.get(EmailSubscription, log.subscription_id)
    if policy is None or subscription is None or not subscription.is_active:
        log.status = "FAILED"
        log.last_error = "Missing policy/subscription or inactive subscription"
        return "FAILED"
    interpretation = (
        (
            await session.execute(
                select(PolicyAIInterpretation).where(
                    PolicyAIInterpretation.policy_id == policy.id,
                    PolicyAIInterpretation.is_active.is_(True),
                )
            )
        )
        .scalars()
        .first()
    )
    if interpretation is None:
        log.status = "FAILED"
        log.last_error = "Missing active interpretation"
        return "FAILED"
    try:
        unsubscribe_url = build_unsubscribe_url(subscription.unsubscribe_token)
        html_body, text_body = render_policy_email(policy, interpretation, unsubscribe_url)
        await send_email(
            subscription.email,
            f"新政策上线：{policy.title}",
            html_body,
            text_body,
        )
        log.attempts = (log.attempts or 0) + 1
        log.status = "SENT"
        log.sent_at = datetime.now()
        log.next_retry_at = None
        log.last_error = None
        return "SENT"
    except Exception as exc:
        log.attempts = (log.attempts or 0) + 1
        log.last_error = str(exc)[:2000]
        if log.attempts >= MAX_NOTIFY_ATTEMPTS:
            log.status = "FAILED"
            log.next_retry_at = None
            return "FAILED"
        log.status = "PENDING"
        log.next_retry_at = datetime.now() + timedelta(minutes=2**log.attempts)
        return "RETRIED"


async def dispatch_pending_emails(
    session: AsyncSession,
    limit: int = 100,
) -> DispatchReport:
    started = monotonic()
    logs = (
        (
            await session.execute(
                select(EmailDispatchLog)
                .where(
                    EmailDispatchLog.status == "PENDING",
                    or_(
                        EmailDispatchLog.next_retry_at.is_(None),
                        EmailDispatchLog.next_retry_at <= datetime.now(),
                    ),
                )
                .order_by(EmailDispatchLog.id)
                .limit(limit)
            )
        )
        .scalars()
        .all()
    )
    sent = 0
    retried = 0
    failed = 0
    skipped = 0
    for log in logs:
        result = await _dispatch_one(session, log)
        await session.commit()
        if result == "SENT":
            sent += 1
        elif result == "RETRIED":
            retried += 1
        elif result == "FAILED":
            failed += 1
        else:
            skipped += 1
    return DispatchReport(
        sent=sent,
        retried=retried,
        failed=failed,
        skipped=skipped,
        duration_ms=int((monotonic() - started) * 1000),
    )

from __future__ import annotations

import argparse
import asyncio
import getpass
import re
import sys
from dataclasses import asdict

import bcrypt
import structlog

from app.ai.clients import DeepSeekClient, VLMClient
from app.collectors.engine import PolicyCollector
from app.collectors.requester import PoliteRequester
from app.collectors.seed import seed_sources
from app.collectors.validity import check_existing_policies
from app.core.logging import configure_logging
from app.db.session import AsyncSessionLocal
from app.extractors.multimodal import MultimodalExtractor
from app.notifiers.email_notifier import dispatch_pending_emails, send_test_email
from app.pipeline import PipelineRunner

logger = structlog.get_logger(__name__)
EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


async def _seed() -> None:
    async with AsyncSessionLocal() as session:
        result = await seed_sources(session)
    logger.info("seed_sources_finished", **asdict(result))


async def _check_validity() -> None:
    requester = PoliteRequester()
    try:
        async with AsyncSessionLocal() as session:
            report = await check_existing_policies(session, requester)
        logger.info("check_validity_finished", **asdict(report))
    finally:
        await requester.close()


async def _dispatch_emails() -> None:
    async with AsyncSessionLocal() as session:
        report = await dispatch_pending_emails(session)
    logger.info("dispatch_emails_finished", **asdict(report))


async def _test_email(to_email: str) -> None:
    await send_test_email(to_email)
    logger.info("test_email_sent", to=to_email)


async def _run(
    limit: int,
    per_source_limit: int,
    source_key: str | None,
    max_pages: int,
) -> None:
    requester = PoliteRequester()
    try:
        async with AsyncSessionLocal() as session:
            extractor = MultimodalExtractor(requester, VLMClient())
            collector = PolicyCollector(session, requester, extractor)
            runner = PipelineRunner(session, collector, DeepSeekClient())
            collection, report = await runner.run(
                limit,
                per_source_limit=per_source_limit,
                source_key=source_key,
                max_pages=max_pages,
            )
        logger.info(
            "run_pipeline_finished",
            **{**asdict(report), "collection_duration_ms": collection.duration_ms},
        )
    finally:
        await requester.close()


def main() -> None:
    parser = argparse.ArgumentParser(description="qingdao-policy-hub offline pipeline")
    subparsers = parser.add_subparsers(dest="command", required=True)
    subparsers.add_parser("seed-sources", help="upsert curated Qingdao official sources")
    subparsers.add_parser("hash-password", help="generate a bcrypt hash for ADMIN_PASSWORD_HASH")
    subparsers.add_parser(
        "check-validity", help="rescan existing official pages and expire invalid policies"
    )
    subparsers.add_parser("dispatch-emails", help="dispatch pending subscription emails")
    test_email_parser = subparsers.add_parser("test-email", help="send a SMTP test email")
    test_email_parser.add_argument("--to", required=True, help="recipient email address")
    run_parser = subparsers.add_parser("run-pipeline", help="collect and pre-interpret policies")
    run_parser.add_argument("--limit", type=int, default=5, help="maximum new policies to process")
    run_parser.add_argument(
        "--per-source-limit",
        type=int,
        default=10,
        help="maximum new policies from one source",
    )
    run_parser.add_argument("--source", default=None, help="only run one source_key")
    run_parser.add_argument(
        "--max-pages",
        type=int,
        default=3,
        choices=range(1, 6),
        help="list pages per source (1-5)",
    )
    args = parser.parse_args()
    configure_logging()
    if args.command == "seed-sources":
        asyncio.run(_seed())
    elif args.command == "check-validity":
        asyncio.run(_check_validity())
    elif args.command == "dispatch-emails":
        asyncio.run(_dispatch_emails())
    elif args.command == "test-email":
        if not isinstance(args.to, str) or not EMAIL_RE.match(args.to.strip()):
            parser.error("--to must be a valid email address")
        asyncio.run(_test_email(args.to.strip()))
    elif args.command == "hash-password":
        password = getpass.getpass("Admin password: ")
        confirmation = getpass.getpass("Confirm password: ")
        if password != confirmation:
            parser.error("passwords do not match")
        if len(password) < 8:
            parser.error("password must be at least 8 characters")
        sys.stdout.write(bcrypt.hashpw(password.encode("utf-8"), bcrypt.gensalt()).decode("utf-8"))
        sys.stdout.write("\n")
    elif args.command == "run-pipeline":
        limit = getattr(args, "limit", 5)
        per_source_limit = getattr(args, "per_source_limit", 10)
        if not isinstance(limit, int) or limit <= 0:
            parser.error("--limit must be greater than zero")
        if not isinstance(per_source_limit, int) or per_source_limit <= 0:
            parser.error("--per-source-limit must be greater than zero")
        asyncio.run(
            _run(
                limit,
                per_source_limit,
                getattr(args, "source", None),
                getattr(args, "max_pages", 3),
            )
        )


if __name__ == "__main__":
    main()

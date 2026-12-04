from __future__ import annotations

import argparse
import asyncio
from dataclasses import asdict

import structlog

from app.ai.clients import DeepSeekClient, VLMClient
from app.collectors.engine import PolicyCollector
from app.collectors.requester import PoliteRequester
from app.collectors.seed import seed_sources
from app.core.logging import configure_logging
from app.db.session import AsyncSessionLocal
from app.extractors.multimodal import MultimodalExtractor
from app.pipeline import PipelineRunner

logger = structlog.get_logger(__name__)


async def _seed() -> None:
    async with AsyncSessionLocal() as session:
        result = await seed_sources(session)
    logger.info("seed_sources_finished", **asdict(result))


async def _run(limit: int) -> None:
    requester = PoliteRequester()
    try:
        async with AsyncSessionLocal() as session:
            extractor = MultimodalExtractor(requester, VLMClient())
            collector = PolicyCollector(session, requester, extractor)
            runner = PipelineRunner(session, collector, DeepSeekClient())
            collection, report = await runner.run(limit)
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
    run_parser = subparsers.add_parser("run-pipeline", help="collect and pre-interpret policies")
    run_parser.add_argument("--limit", type=int, default=5, help="maximum new policies to process")
    args = parser.parse_args()
    limit = getattr(args, "limit", None)
    if limit is not None and limit <= 0:
        parser.error("--limit must be greater than zero")

    configure_logging()
    if args.command == "seed-sources":
        asyncio.run(_seed())
    elif args.command == "run-pipeline":
        asyncio.run(_run(args.limit))


if __name__ == "__main__":
    main()

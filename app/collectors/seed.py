from __future__ import annotations

from dataclasses import dataclass

import structlog
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import PolicySource

logger = structlog.get_logger(__name__)


@dataclass(frozen=True)
class SeedSource:
    source_key: str
    name: str
    base_url: str
    list_selector: str
    title_selector: str | None
    date_selector: str | None
    category_hint: str


SEED_SOURCES: tuple[SeedSource, ...] = (
    SeedSource(
        source_key="qingdao_zhufang_rczf",
        name="青岛市人才住房信息管理系统 · 分配公告",
        base_url="https://zhufang.qingdao.gov.cn/rczf",
        list_selector="div.event-content h4",
        title_selector="a",
        date_selector=None,
        category_hint="rental_housing",
    ),
    SeedSource(
        source_key="qingdao_hrss_jycy",
        name="青岛人社 · 就业创业通知公告",
        base_url="https://hrss.qingdao.gov.cn/zq_47/jycy_47/tzgg_47/",
        list_selector="div.zjk.zcfgm div.listChangeDiv a",
        title_selector=None,
        date_selector="em",
        category_hint="employment",
    ),
    SeedSource(
        source_key="qingdao_qd_jyzc",
        name="青岛政务网 · 就业服务就业政策",
        base_url="http://www.qingdao.gov.cn/zfwf/zdlyzl/jiuyefw/jyzc/",
        list_selector="div.right_list_news ul li",
        title_selector="a.name",
        date_selector="span.dateTime",
        category_hint="employment",
    ),
    SeedSource(
        source_key="qingdao_qd_jyzxgg",
        name="青岛政务网 · 就业服务最新公告",
        base_url="http://www.qingdao.gov.cn/zfwf/zdlyzl/jiuyefw/zxgg/",
        list_selector="div.right_list_news ul li",
        title_selector="a.name",
        date_selector="span.dateTime",
        category_hint="employment",
    ),
    SeedSource(
        source_key="qingdao_qd_zfzc",
        name="青岛政务网 · 住房服务住房政策",
        base_url="http://www.qingdao.gov.cn/zfwf/zdlyzl/zffw/zfzc/",
        list_selector="div.right_list_news ul li",
        title_selector="a.name",
        date_selector="span.dateTime",
        category_hint="housing_subsidy",
    ),
    SeedSource(
        source_key="qingdao_qd_zfzxgg",
        name="青岛政务网 · 住房服务最新公告",
        base_url="http://www.qingdao.gov.cn/zfwf/zdlyzl/zffw/zxgg/",
        list_selector="div.right_list_news ul li",
        title_selector="a.name",
        date_selector="span.dateTime",
        category_hint="rental_housing",
    ),
)


@dataclass(frozen=True)
class SeedResult:
    created: int
    updated: int


async def seed_sources(session: AsyncSession) -> SeedResult:
    """Idempotently upsert the curated Qingdao official source registry."""
    created = 0
    updated = 0
    for seed in SEED_SOURCES:
        existing = (
            await session.execute(
                select(PolicySource).where(PolicySource.source_key == seed.source_key)
            )
        ).scalar_one_or_none()
        if existing is None:
            session.add(
                PolicySource(
                    source_key=seed.source_key,
                    name=seed.name,
                    base_url=seed.base_url,
                    list_selector=seed.list_selector,
                    title_selector=seed.title_selector,
                    date_selector=seed.date_selector,
                    category_hint=seed.category_hint,
                    is_enabled=True,
                )
            )
            created += 1
            continue
        existing.name = seed.name
        existing.base_url = seed.base_url
        existing.list_selector = seed.list_selector
        existing.title_selector = seed.title_selector
        existing.date_selector = seed.date_selector
        existing.category_hint = seed.category_hint
        updated += 1
    await session.commit()
    logger.info("policy_sources_seeded", created=created, updated=updated)
    return SeedResult(created=created, updated=updated)

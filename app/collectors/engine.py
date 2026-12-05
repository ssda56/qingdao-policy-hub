from __future__ import annotations

import contextlib
import re
from dataclasses import dataclass, field
from datetime import datetime
from time import monotonic
from urllib.parse import urljoin, urlsplit

import structlog
from bs4 import BeautifulSoup
from bs4.element import Tag
from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.collectors.dedup import (
    compute_content_hash,
    compute_dedup_key,
    compute_url_hash,
    normalize_url,
)
from app.collectors.requester import PoliteRequester
from app.collectors.validity import expire_policy
from app.core.config import get_settings
from app.db.models import CollectorRun, Policy, PolicySource, PolicyStatus
from app.extractors.multimodal import MultimodalExtractor, extract_policy_validity
from app.matching.engine import invalidate_policy_cache

logger = structlog.get_logger(__name__)

DATE_RE = re.compile(r"(\d{4})[-/.年](\d{1,2})[-/.月](\d{1,2})")
DATE_SUFFIX_RE = re.compile(r"\s*[\[【(（]?\d{4}[-/.年]\d{1,2}[-/.月]\d{1,2}日?[\]】)）]?\s*$")
GRAPHIC_SIGNAL_KEYWORDS = ("图解", "一图读懂", "图文解读", "图片解读", "政策解读")
GRAPHIC_CONTEXT_KEYWORDS = (
    "青年",
    "高校",
    "毕业生",
    "就业",
    "创业",
    "人才",
    "住房",
    "补贴",
    "租赁",
    "保障",
    "公积金",
    "安居",
    "购房",
)


def _title_is_relevant(
    title: str,
    keywords: tuple[str, ...],
    excluded_keywords: tuple[str, ...],
) -> bool:
    if any(keyword in title for keyword in excluded_keywords):
        return False
    if not keywords or any(keyword in title for keyword in keywords):
        return True
    return any(signal in title for signal in GRAPHIC_SIGNAL_KEYWORDS) and any(
        context in title for context in GRAPHIC_CONTEXT_KEYWORDS
    )


@dataclass(frozen=True)
class PolicyLink:
    title: str
    url: str
    published_at: datetime | None


@dataclass
class CollectionReport:
    sources_processed: int = 0
    fetched_count: int = 0
    created_count: int = 0
    updated_count: int = 0
    skipped_count: int = 0
    filtered_count: int = 0
    expired_count: int = 0
    vlm_triggered_count: int = 0
    failed_items: int = 0
    failed_sources: int = 0
    policy_ids: list[int] = field(default_factory=list)
    per_source_created: dict[str, int] = field(default_factory=dict)
    duration_ms: int = 0


def _keyword_list(raw: str) -> tuple[str, ...]:
    return tuple(item.strip() for item in raw.split(",") if item.strip())


def _extract_title(item: Tag, link: Tag, title_selector: str | None) -> str:
    title_attr = link.get("title")
    if title_attr:
        title = str(title_attr)
    else:
        title_node = item.select_one(title_selector) if title_selector else None
        title = (title_node or link).get_text(" ", strip=True)
    return DATE_SUFFIX_RE.sub("", " ".join(title.split())).strip()


def _extract_date(item: Tag, date_selector: str | None) -> datetime | None:
    node = item.select_one(date_selector) if date_selector else None
    text = node.get_text(" ", strip=True) if node is not None else item.get_text(" ", strip=True)
    match = DATE_RE.search(text)
    if match is None:
        return None
    year, month, day = (int(value) for value in match.groups())
    try:
        return datetime(year, month, day)
    except ValueError:
        return None


def parse_source_links(
    html: str,
    source: PolicySource,
    keywords: tuple[str, ...],
    excluded_keywords: tuple[str, ...] = (),
) -> list[PolicyLink]:
    """Parse a declarative source into keyword-filtered, in-page deduplicated links."""
    soup = BeautifulSoup(html, "lxml")
    links: list[PolicyLink] = []
    seen_urls: set[str] = set()
    seen_titles: set[str] = set()
    for item in soup.select(source.list_selector):
        if not isinstance(item, Tag):
            continue
        link = item if item.name == "a" else item.find("a", href=True)
        if not isinstance(link, Tag):
            continue
        href = str(link.get("href", "")).strip()
        if not href or href.startswith(("javascript:", "#")):
            continue
        url = normalize_url(urljoin(source.base_url, href))
        if urlsplit(url).scheme not in {"http", "https"}:
            continue
        title = _extract_title(item, link, source.title_selector)
        if not title:
            continue
        if not _title_is_relevant(title, keywords, excluded_keywords):
            continue
        url_hash = compute_url_hash(url)
        dedup_key = compute_dedup_key(title)
        if url_hash in seen_urls or dedup_key in seen_titles:
            continue
        seen_urls.add(url_hash)
        seen_titles.add(dedup_key)
        links.append(
            PolicyLink(
                title=title,
                url=url,
                published_at=_extract_date(item, source.date_selector),
            )
        )
    return links


def _page_url(base_url: str, page: int) -> str | None:
    """Qingdao government list pages expose page 2+ as index_1.shtml, index_2.shtml..."""
    if page <= 1:
        return base_url
    if not base_url.endswith("/"):
        return None
    return urljoin(base_url, f"index_{page - 1}.shtml")


class PolicyCollector:
    """Declarative collector with multi-page paging, keyword filters and per-source quota."""

    def __init__(
        self,
        session: AsyncSession,
        requester: PoliteRequester,
        extractor: MultimodalExtractor,
        keywords: tuple[str, ...] | None = None,
        excluded_keywords: tuple[str, ...] | None = None,
    ) -> None:
        settings = get_settings()
        self._session = session
        self._requester = requester
        self._extractor = extractor
        self._keywords = keywords or _keyword_list(settings.collector_keywords)
        self._excluded = excluded_keywords or _keyword_list(settings.collector_excluded_keywords)
        self._default_max_pages = settings.collector_max_pages

    async def collect(
        self,
        limit: int,
        per_source_limit: int | None = None,
        source_key: str | None = None,
        max_pages: int | None = None,
    ) -> CollectionReport:
        report = CollectionReport()
        if limit <= 0:
            return report
        started = monotonic()
        remaining = limit
        page_limit = max(1, max_pages or self._default_max_pages)
        source_limit = max(1, per_source_limit or limit)
        stmt = (
            select(PolicySource).where(PolicySource.is_enabled.is_(True)).order_by(PolicySource.id)
        )
        if source_key:
            stmt = stmt.where(PolicySource.source_key == source_key)
        sources = (await self._session.execute(stmt)).scalars().all()
        for source in sources:
            if remaining <= 0:
                break
            report.sources_processed += 1
            source_id = source.id
            source_key = source.source_key
            initial_failures = source.consecutive_failures or 0
            source_remaining = source_limit
            run = CollectorRun(
                source_id=source_id,
                status="RUNNING",
                fetched_count=0,
                new_count=0,
                vlm_triggered_count=0,
                duration_ms=0,
                started_at=datetime.now(),
            )
            self._session.add(run)
            await self._session.flush()
            source_started = monotonic()
            item_errors: list[str] = []
            pages_fetched = 0
            source_filtered = 0
            source_expired = 0
            try:
                for page in range(1, page_limit + 1):
                    if remaining <= 0 or source_remaining <= 0:
                        break
                    page_url = _page_url(source.base_url, page)
                    if page_url is None:
                        break
                    try:
                        html = await self._requester.fetch_text(page_url)
                    except Exception as exc:
                        if page == 1:
                            raise
                        item_errors.append(f"page {page}: {type(exc).__name__}: {exc}")
                        logger.warning(
                            "source_page_failed",
                            source_key=source_key,
                            page=page,
                            error=type(exc).__name__,
                        )
                        break
                    pages_fetched += 1
                    links = parse_source_links(
                        html,
                        source,
                        self._keywords,
                        self._excluded,
                    )
                    run.fetched_count = (run.fetched_count or 0) + len(links)
                    report.fetched_count += len(links)
                    for link in links:
                        if remaining <= 0 or source_remaining <= 0:
                            break
                        try:
                            detail_html = await self._requester.fetch_text(link.url)
                        except Exception as exc:
                            report.failed_items += 1
                            item_errors.append(f"{link.url}: {type(exc).__name__}: {exc}")
                            logger.warning(
                                "policy_detail_failed",
                                source_key=source_key,
                                url=link.url,
                                error=type(exc).__name__,
                            )
                            continue
                        url_hash = compute_url_hash(link.url)
                        dedup_key = compute_dedup_key(link.title)
                        existing = (
                            (
                                await self._session.execute(
                                    select(Policy)
                                    .where(
                                        or_(
                                            Policy.url_hash == url_hash,
                                            Policy.dedup_key == dedup_key,
                                        )
                                    )
                                    .limit(1)
                                )
                            )
                            .scalars()
                            .first()
                        )
                        validity = extract_policy_validity(detail_html, link.title)
                        if validity.is_invalid:
                            report.filtered_count += 1
                            source_filtered += 1
                            if existing is not None and existing.status in {
                                PolicyStatus.PENDING_REVIEW.value,
                                PolicyStatus.PUBLISHED.value,
                            }:
                                self._session.add(expire_policy(existing, validity))
                                await self._session.commit()
                                invalidate_policy_cache()
                                report.expired_count += 1
                                source_expired += 1
                            logger.info(
                                "invalid_policy_filtered",
                                source_key=source_key,
                                url=link.url,
                                policy_id=existing.id if existing is not None else None,
                                field=validity.field,
                                value=validity.value,
                            )
                            continue
                        try:
                            document = await self._extractor.extract(
                                detail_html, link.url, link.title
                            )
                        except Exception as exc:
                            report.failed_items += 1
                            item_errors.append(f"{link.url}: {type(exc).__name__}: {exc}")
                            logger.warning(
                                "policy_detail_failed",
                                source_key=source_key,
                                url=link.url,
                                error=type(exc).__name__,
                            )
                            continue
                        content_hash = compute_content_hash(document.plain_text)
                        if existing is not None and existing.content_hash == content_hash:
                            report.skipped_count += 1
                            continue
                        if existing is None:
                            policy = Policy(
                                source_id=source_id,
                                url_hash=url_hash,
                                dedup_key=dedup_key,
                                title=link.title,
                                original_url=link.url,
                                content_type=document.content_type.value,
                                media_urls=list(document.media_urls),
                                raw_content=document.plain_text,
                                content_hash=content_hash,
                                status=PolicyStatus.DISCOVERED.value,
                            )
                            self._session.add(policy)
                            await self._session.flush()
                            run.new_count = (run.new_count or 0) + 1
                            report.created_count += 1
                        else:
                            existing.source_id = source_id
                            existing.url_hash = url_hash
                            existing.dedup_key = dedup_key
                            existing.title = link.title
                            existing.original_url = link.url
                            existing.content_type = document.content_type.value
                            existing.media_urls = list(document.media_urls)
                            existing.raw_content = document.plain_text
                            existing.content_hash = content_hash
                            existing.status = PolicyStatus.DISCOVERED.value
                            await self._session.flush()
                            policy = existing
                            report.updated_count += 1
                        report.policy_ids.append(policy.id)
                        report.per_source_created[source_key] = (
                            report.per_source_created.get(source_key, 0) + 1
                        )
                        remaining -= 1
                        source_remaining -= 1
                        if document.needs_vlm:
                            run.vlm_triggered_count = (run.vlm_triggered_count or 0) + 1
                            report.vlm_triggered_count += 1
                        await self._session.commit()
                if item_errors:
                    run.status = "PARTIAL"
                    run.error_message = "; ".join(item_errors)[:2000]
                else:
                    run.status = "SUCCESS"
                source.last_success_at = datetime.now()
                source.consecutive_failures = 0
                logger.info(
                    "source_collection_finished",
                    source_key=source_key,
                    pages=pages_fetched,
                    fetched=run.fetched_count,
                    new=run.new_count,
                    filtered=source_filtered,
                    expired=source_expired,
                )
            except Exception as exc:
                run.status = "FAILED"
                run.error_message = f"{type(exc).__name__}: {exc}"[:2000]
                with contextlib.suppress(Exception):
                    source.consecutive_failures = initial_failures + 1
                report.failed_sources += 1
                logger.warning(
                    "source_collection_failed",
                    source_key=source_key,
                    error=type(exc).__name__,
                )
            finally:
                run.duration_ms = int((monotonic() - source_started) * 1000)
                try:
                    await self._session.commit()
                except Exception as exc:
                    await self._session.rollback()
                    report.failed_sources += 1
                    logger.warning(
                        "collector_run_update_failed",
                        source_key=source_key,
                        error=type(exc).__name__,
                    )
                    break
        report.duration_ms = int((monotonic() - started) * 1000)
        return report

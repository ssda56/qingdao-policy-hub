from __future__ import annotations

from datetime import datetime
from typing import Any

import pytest

from app.collectors.dedup import compute_content_hash
from app.collectors.engine import PolicyCollector, parse_source_links
from app.db.models import CollectorRun, ContentType, Policy, PolicyAuditLog, PolicySource
from app.extractors.multimodal import ExtractedDocument


def _source(**kwargs: object) -> PolicySource:
    values: dict[str, object] = {
        "source_key": "test-source",
        "name": "测试源",
        "base_url": "https://example.gov.cn/list/",
        "list_selector": "div.items a",
        "title_selector": None,
        "date_selector": "em",
        "category_hint": "employment",
    }
    values.update(kwargs)
    return PolicySource(**values)


def test_parse_filters_keywords_and_normalizes_url() -> None:
    html = """
    <div class="items">
      <a href="/policy/1?utm_source=wechat&amp;_t=1" title="高校毕业生就业创业补贴公告">
        高校毕业生就业创业补贴公告 <em>【2026-11-27】</em>
      </a>
      <a href="/policy/2" title="普通采购公告">普通采购公告 <em>【2026-11-26】</em></a>
    </div>
    """
    links = parse_source_links(
        html,
        _source(),
        keywords=("毕业生",),
        excluded_keywords=("采购",),
    )
    assert len(links) == 1
    assert links[0].url == "https://example.gov.cn/policy/1"
    assert links[0].title == "高校毕业生就业创业补贴公告"
    assert links[0].published_at == datetime(2026, 11, 27)


def test_parse_uses_title_selector_and_deduplicates_url_and_title() -> None:
    html = """
    <div class="items">
      <h4><a href="/a">人才住房配租公告 2026-10-30</a></h4>
      <h4><a href="/a?utm_source=x">人才住房配租公告 2026-10-30</a></h4>
      <h4><a href="/b">人才住房配租公告 2026-10-30</a></h4>
      <h4><a href="/c">租赁型人才住房配租公告</a></h4>
    </div>
    """
    links = parse_source_links(
        html,
        _source(list_selector="div.items h4", title_selector="a"),
        keywords=("人才住房",),
    )
    assert [link.url for link in links] == [
        "https://example.gov.cn/a",
        "https://example.gov.cn/c",
    ]
    assert links[0].title == "人才住房配租公告"


class _FakeResult:
    def __init__(self, items: list[Any]) -> None:
        self._items = items

    def scalars(self) -> _FakeResult:
        return self

    def all(self) -> list[Any]:
        return self._items

    def first(self) -> Any | None:
        return self._items[0] if self._items else None


class _FakeSession:
    def __init__(
        self,
        sources: list[PolicySource],
        existing: Policy | None = None,
    ) -> None:
        self._sources = sources
        self._existing = existing
        self.added: list[Any] = []
        self._next_id = 1
        self._source_query_done = False

    def add(self, obj: Any) -> None:
        self.added.append(obj)

    async def flush(self) -> None:
        for obj in self.added:
            if isinstance(obj, Policy) and obj.id is None:
                obj.id = self._next_id
                self._next_id += 1

    async def execute(self, statement: Any) -> _FakeResult:
        if not self._source_query_done:
            self._source_query_done = True
            return _FakeResult(self._sources)
        return _FakeResult([self._existing] if self._existing is not None else [])

    async def commit(self) -> None:
        return None


class _FakeRequester:
    async def fetch_text(self, url: str) -> str:
        if url.endswith("/list/"):
            return """
            <div class="items">
              <a href="/a" title="高校毕业生就业补贴公告">A</a>
              <a href="/b" title="高校毕业生住房补贴公告">B</a>
              <a href="/c" title="高校毕业生创业补贴公告">C</a>
            </div>
            """
        return "<p>详情正文</p>"


class _FakeExtractor:
    async def extract(self, html: str, page_url: str, title: str = "") -> ExtractedDocument:
        return ExtractedDocument(
            content_type=ContentType.TEXT,
            plain_text="详情正文" * 80,
            media_urls=[],
            needs_vlm=False,
        )


@pytest.mark.asyncio
async def test_collector_persists_run_counts() -> None:
    source = _source(id=1)
    session = _FakeSession([source])
    collector = PolicyCollector(
        session,  # type: ignore[arg-type]
        _FakeRequester(),  # type: ignore[arg-type]
        _FakeExtractor(),  # type: ignore[arg-type]
        keywords=("高校毕业生",),
        excluded_keywords=(),
    )
    report = await collector.collect(3)
    run = next(item for item in session.added if isinstance(item, CollectorRun))
    assert report.created_count == 3
    assert run.fetched_count == 3
    assert run.new_count == 3
    assert run.status == "SUCCESS"
    assert len([item for item in session.added if isinstance(item, Policy)]) == 3


@pytest.mark.asyncio
async def test_collector_skips_unchanged_content_hash() -> None:
    source = _source(id=1)
    existing = Policy(
        id=99,
        title="已存在政策",
        content_hash=compute_content_hash("详情正文" * 80),
        status="PENDING_REVIEW",
    )
    session = _FakeSession([source], existing=existing)
    collector = PolicyCollector(
        session,  # type: ignore[arg-type]
        _FakeRequester(),  # type: ignore[arg-type]
        _FakeExtractor(),  # type: ignore[arg-type]
        keywords=("高校毕业生",),
        excluded_keywords=(),
    )
    report = await collector.collect(3)
    run = next(item for item in session.added if isinstance(item, CollectorRun))
    assert report.created_count == 0
    assert report.skipped_count == 3
    assert run.fetched_count == 3
    assert run.new_count == 0
    assert not [item for item in session.added if isinstance(item, Policy)]


class _PagedRequester:
    def __init__(self) -> None:
        self.requested: list[str] = []

    async def fetch_text(self, url: str) -> str:
        self.requested.append(url)
        if url == "https://example.gov.cn/list/":
            return '<div class="items"><a href="/a" title="高校毕业生就业补贴公告">A</a></div>'
        if url == "https://example.gov.cn/list/index_1.shtml":
            return '<div class="items"><a href="/b" title="高校毕业生创业补贴公告">B</a></div>'
        return "<p>详情正文</p>"


class _TwoSourceRequester:
    async def fetch_text(self, url: str) -> str:
        if url.endswith("/list/"):
            return (
                '<div class="items">'
                '<a href="/a" title="高校毕业生就业补贴公告">A</a>'
                '<a href="/b" title="高校毕业生创业补贴公告">B</a>'
                "</div>"
            )
        return "<p>详情正文</p>"


@pytest.mark.asyncio
async def test_collector_fetches_multiple_pages() -> None:
    source = _source(id=1)
    session = _FakeSession([source])
    requester = _PagedRequester()
    collector = PolicyCollector(
        session,  # type: ignore[arg-type]
        requester,  # type: ignore[arg-type]
        _FakeExtractor(),  # type: ignore[arg-type]
        keywords=("高校毕业生",),
        excluded_keywords=(),
    )
    report = await collector.collect(2, per_source_limit=2, max_pages=2)
    run = next(item for item in session.added if isinstance(item, CollectorRun))
    assert report.created_count == 2
    assert report.fetched_count == 2
    assert "https://example.gov.cn/list/index_1.shtml" in requester.requested
    assert run.fetched_count == 2
    assert run.new_count == 2


@pytest.mark.asyncio
async def test_per_source_limit_prevents_one_source_dominating() -> None:
    sources = [
        _source(id=1, source_key="source-one", base_url="https://one.example/list/"),
        _source(id=2, source_key="source-two", base_url="https://two.example/list/"),
    ]
    session = _FakeSession(sources)
    collector = PolicyCollector(
        session,  # type: ignore[arg-type]
        _TwoSourceRequester(),  # type: ignore[arg-type]
        _FakeExtractor(),  # type: ignore[arg-type]
        keywords=("高校毕业生",),
        excluded_keywords=(),
    )
    report = await collector.collect(5, per_source_limit=1, max_pages=1)
    assert report.created_count == 2
    assert report.per_source_created == {"source-one": 1, "source-two": 1}


class _InvalidRequester:
    async def fetch_text(self, url: str) -> str:
        if url.endswith("/list/"):
            return (
                '<div class="items"><a href="/invalid" title="高校毕业生就业补贴公告">A</a></div>'
            )
        return """
        <html><body>
          <table class="policy-meta">
            <tr><th>有效性</th><td>失效</td></tr>
            <tr><th>文件状态</th><td>已废止</td></tr>
          </table>
          <p>正文很短</p>
        </body></html>
        """


class _ExplodingExtractor:
    async def extract(self, html: str, page_url: str, title: str = "") -> ExtractedDocument:
        raise AssertionError("extractor must not be called for invalid policy")


@pytest.mark.asyncio
async def test_invalid_new_policy_is_filtered_before_vlm() -> None:
    source = _source(id=1)
    session = _FakeSession([source])
    collector = PolicyCollector(
        session,  # type: ignore[arg-type]
        _InvalidRequester(),  # type: ignore[arg-type]
        _ExplodingExtractor(),  # type: ignore[arg-type]
        keywords=("高校毕业生",),
        excluded_keywords=(),
    )
    report = await collector.collect(1)
    assert report.filtered_count == 1
    assert report.created_count == 0
    assert report.vlm_triggered_count == 0
    assert not [item for item in session.added if isinstance(item, Policy)]


@pytest.mark.asyncio
async def test_existing_invalid_policy_is_auto_expired_with_audit() -> None:
    source = _source(id=1)
    existing = Policy(
        id=99,
        title="高校毕业生就业补贴公告",
        status="PENDING_REVIEW",
        content_hash="a" * 64,
    )
    session = _FakeSession([source], existing=existing)
    collector = PolicyCollector(
        session,  # type: ignore[arg-type]
        _InvalidRequester(),  # type: ignore[arg-type]
        _ExplodingExtractor(),  # type: ignore[arg-type]
        keywords=("高校毕业生",),
        excluded_keywords=(),
    )
    report = await collector.collect(1)
    assert report.filtered_count == 1
    assert report.expired_count == 1
    assert existing.status == "EXPIRED"
    audit = next(item for item in session.added if isinstance(item, PolicyAuditLog))
    assert audit.action == "AUTO_EXPIRE"
    assert audit.reviewer == "system"
    assert audit.from_status == "PENDING_REVIEW"
    assert audit.to_status == "EXPIRED"


def test_graphic_title_passes_when_theme_context_is_present() -> None:
    html = """
    <div class="items">
      <a href="/graphic" title="一图读懂青岛市住房公积金缴存使用政策">图解</a>
      <a href="/noise" title="一图读懂招聘会活动安排">招聘</a>
    </div>
    """
    links = parse_source_links(
        html,
        _source(),
        keywords=("高校毕业生",),
        excluded_keywords=("招聘",),
    )
    assert [link.url for link in links] == ["https://example.gov.cn/graphic"]

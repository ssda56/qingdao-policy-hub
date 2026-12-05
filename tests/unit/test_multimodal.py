from __future__ import annotations

import io

import pytest
from docx import Document

from app.db.models import ContentType
from app.extractors.multimodal import (
    MultimodalExtractor,
    extract_detail_assets,
    extract_policy_validity,
)


class FakeRequester:
    def __init__(self, payloads: dict[str, bytes]) -> None:
        self.payloads = payloads
        self.requested: list[tuple[str, str | None]] = []

    async def fetch_bytes(
        self,
        url: str,
        max_bytes: int = 25_000_000,
        referer: str | None = None,
    ) -> bytes:
        self.requested.append((url, referer))
        return self.payloads[url]


class FakeVLM:
    def __init__(self, text: str = "VLM识别正文") -> None:
        self.text = text
        self.calls: list[list[str]] = []

    async def extract_text_from_images(self, image_urls: list[str]) -> str:
        self.calls.append(image_urls)
        return self.text


def _docx_bytes(text: str) -> bytes:
    document = Document()
    document.add_paragraph(text)
    buffer = io.BytesIO()
    document.save(buffer)
    return buffer.getvalue()


def test_router_prefers_long_text_without_vlm() -> None:
    html = "<p>" + "政策正文" * 80 + "</p><img src='/logo.png'><a href='/a.pdf'>附件</a>"
    route = extract_detail_assets(html, "https://example.gov.cn/page", min_text_chars=150)
    assert route.content_type == ContentType.TEXT
    assert route.needs_vlm is False
    assert route.media_urls == ["https://example.gov.cn/a.pdf"]


def test_router_routes_short_image_page_to_vlm() -> None:
    html = "<p>短正文</p><img src='/notice.png'><img src='/qrcode.png'>"
    route = extract_detail_assets(html, "https://example.gov.cn/page", min_text_chars=150)
    assert route.content_type == ContentType.IMAGE
    assert route.needs_vlm is True
    assert route.media_urls == ["https://example.gov.cn/notice.png"]


@pytest.mark.asyncio
async def test_image_page_downloads_with_referer_and_sends_data_urls() -> None:
    requester = FakeRequester(
        {
            "https://example.gov.cn/1.png": b"first-image",
            "https://example.gov.cn/2.png": b"second-image",
        }
    )
    vlm = FakeVLM()
    extractor = MultimodalExtractor(requester, vlm)  # type: ignore[arg-type]
    document = await extractor.extract(
        "<p>短正文</p><img src='/1.png'><img src='/2.png'>",
        "https://example.gov.cn/page",
    )
    assert document.content_type == ContentType.IMAGE
    assert requester.requested == [
        ("https://example.gov.cn/1.png", "https://example.gov.cn/page"),
        ("https://example.gov.cn/2.png", "https://example.gov.cn/page"),
    ]
    assert len(vlm.calls) == 1
    assert vlm.calls[0][0].startswith("data:image/png;base64,")
    assert vlm.calls[0][1].startswith("data:image/png;base64,")
    assert document.media_urls == [
        "https://example.gov.cn/1.png",
        "https://example.gov.cn/2.png",
    ]
    assert document.plain_text.endswith("VLM识别正文")


@pytest.mark.asyncio
async def test_docx_attachment_is_extracted_locally() -> None:
    attachment_text = "高校毕业生住房补贴附件正文" * 20
    requester = FakeRequester({"https://example.gov.cn/a.docx": _docx_bytes(attachment_text)})
    vlm = FakeVLM()
    extractor = MultimodalExtractor(requester, vlm)  # type: ignore[arg-type]
    document = await extractor.extract(
        "<p>短正文</p><a href='/a.docx'>下载附件</a>",
        "https://example.gov.cn/page",
    )
    assert document.content_type == ContentType.ATTACHMENT
    assert document.needs_vlm is False
    assert attachment_text in document.plain_text
    assert document.media_urls == ["https://example.gov.cn/a.docx"]
    assert vlm.calls == []


@pytest.mark.asyncio
async def test_scanned_pdf_is_rendered_and_routed_to_vlm(monkeypatch: pytest.MonkeyPatch) -> None:
    requester = FakeRequester({"https://example.gov.cn/a.pdf": b"%PDF-scan"})
    vlm = FakeVLM("扫描件识别正文")
    monkeypatch.setattr(
        "app.extractors.multimodal._pdf_text_and_rendered",
        lambda data: ("", ["data:image/png;base64,AAAA"]),
    )
    extractor = MultimodalExtractor(requester, vlm)  # type: ignore[arg-type]
    document = await extractor.extract(
        "<p>短正文</p><a href='/a.pdf'>扫描附件</a>",
        "https://example.gov.cn/page",
    )
    assert document.content_type == ContentType.ATTACHMENT
    assert document.needs_vlm is True
    assert document.media_urls == ["https://example.gov.cn/a.pdf"]
    assert vlm.calls == [["data:image/png;base64,AAAA"]]
    assert "扫描件识别正文" in document.plain_text


def test_validity_metadata_table_marks_invalid() -> None:
    html = """
    <table class="gov-meta">
      <tr><th>有效性</th><td>失效</td></tr>
      <tr><td>文件状态</td><td>已废止</td></tr>
    </table>
    <p>正文</p>
    """
    validity = extract_policy_validity(html, "青岛市高校毕业生就业补贴公告")
    assert validity.is_invalid is True
    assert validity.field == "有效性"
    assert validity.value == "失效"


def test_validity_metadata_effective_is_not_invalid() -> None:
    html = "<table><tr><th>有效性</th><td>有效</td></tr></table>"
    validity = extract_policy_validity(html, "青岛市青年人才政策")
    assert validity.is_invalid is False


def test_validity_title_explicitly_marks_invalid() -> None:
    validity = extract_policy_validity("<p>正文</p>", "关于某政策已废止的通知")
    assert validity.is_invalid is True
    assert validity.field == "标题"


def test_content_container_short_body_with_navigation_and_lazy_image() -> None:
    html = """
    <html><body>
      <header><a href="/">首页</a><span>导航菜单</span></header>
      <div class="content_box">
        <p>短导语</p>
        <img data-src="./W020260303526993970694.jpg" src="/placeholder.png">
      </div>
      <footer><p>版权所有 备案信息</p></footer>
    </body></html>
    """
    route = extract_detail_assets(
        html,
        "http://www.qingdao.gov.cn/zwgk/xxgk/gjjgl/gkml/gzxx/202603/t20260303.shtml",
        min_text_chars=150,
        title="一图读懂青岛市住房公积金缴存使用政策",
    )
    assert route.content_type == ContentType.IMAGE
    assert route.needs_vlm is True
    assert "导航菜单" not in route.plain_text
    assert "版权所有" not in route.plain_text
    assert route.media_urls == [
        "http://www.qingdao.gov.cn/zwgk/xxgk/gjjgl/gkml/gzxx/202603/W020260303526993970694.jpg"
    ]


def test_graphic_title_forces_image_even_with_long_content() -> None:
    html = (
        """
    <div class="content_box">
      <p>"""
        + "政策正文" * 100
        + """</p>
      <img data-original="./content.jpg">
    </div>
    """
    )
    route = extract_detail_assets(
        html,
        "https://example.gov.cn/policy",
        min_text_chars=150,
        title="【图片解读】青岛市青年人才住房政策",
    )
    assert route.content_type == ContentType.IMAGE
    assert route.needs_vlm is True
    assert route.media_urls == ["https://example.gov.cn/content.jpg"]


def test_qdgjj_detailcontent_excludes_footer_images() -> None:
    html = """
    <html><body>
      <div class="nav"><img src="../../images/headerbg1.jpg"></div>
      <div class="detailcontent">
        <p>短导语</p>
        <img src="./W020250826592676316058.jpg">
      </div>
      <div class="bt-footer">
        <img src="../../images/beian.png">
        <img src="../../images/wx.jpg">
      </div>
    </body></html>
    """
    route = extract_detail_assets(
        html,
        "https://www.qdgjj.com/gzdt_108/202508/t20250826.shtml",
        min_text_chars=150,
        title="【图解公积金】单位公积金经办人线上变更指南",
    )
    assert route.content_type == ContentType.IMAGE
    assert route.needs_vlm is True
    assert route.media_urls == ["https://www.qdgjj.com/gzdt_108/202508/W020250826592676316058.jpg"]

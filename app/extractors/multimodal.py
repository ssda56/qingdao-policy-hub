from __future__ import annotations

import asyncio
import base64
import io
import mimetypes
import re
from dataclasses import dataclass
from urllib.parse import urljoin

import pdfplumber
import structlog
from bs4 import BeautifulSoup
from bs4.element import Tag
from docx import Document

from app.ai.clients import VLMClient
from app.collectors.requester import PoliteRequester
from app.core.config import get_settings
from app.db.models import ContentType

logger = structlog.get_logger(__name__)

IGNORED_IMAGE_KEYWORDS = (
    "qrcode",
    "qr_",
    "ewm",
    "logo",
    "icon",
    "banner",
    "share",
    "weixin",
    "qxsc",
    "/sc.png",
)
ATTACHMENT_SUFFIXES = (".pdf", ".docx")
MAX_ATTACHMENTS = 5
MAX_PDF_PAGES_TO_VLM = 4
SCANNED_PDF_MIN_TEXT_CHARS = 100
MAX_VLM_IMAGES = 8
MAX_IMAGE_BYTES = 8_000_000
CONTENT_SELECTORS = (
    "#zoom",
    ".TRS_Editor",
    ".article-content",
    ".detail-content",
    ".content_box",
    ".detailcontent",
    ".news-content",
    ".article_con",
    "article",
)
GRAPHIC_TITLE_SIGNALS = ("图解", "一图读懂", "图文解读", "图片解读")
VALIDITY_FIELDS = ("有效性", "时效性", "文件状态")
INVALID_STATUS_VALUES = ("失效", "已失效", "废止", "已废止", "过期", "已过期")
INVALID_TITLE_VALUES = ("已废止", "已失效")


@dataclass(frozen=True)
class PolicyValidity:
    is_invalid: bool
    field: str | None = None
    value: str | None = None


@dataclass(frozen=True)
class ExtractedDocument:
    content_type: ContentType
    plain_text: str
    media_urls: list[str]
    needs_vlm: bool


def extract_policy_validity(html: str, title: str = "") -> PolicyValidity:
    """Parse Qingdao page metadata before body cleaning/VLM routing."""
    if any(token in title for token in INVALID_TITLE_VALUES):
        return PolicyValidity(True, field="标题", value=title)

    soup = BeautifulSoup(html, "lxml")
    for tag in soup(["script", "style", "noscript"]):
        tag.decompose()

    for row in soup.find_all("tr"):
        cells = [cell.get_text(" ", strip=True) for cell in row.find_all(["th", "td"])]
        for index, cell in enumerate(cells[:-1]):
            for field in VALIDITY_FIELDS:
                if field in cell:
                    value = cells[index + 1]
                    if any(token in value for token in INVALID_STATUS_VALUES):
                        return PolicyValidity(True, field=field, value=value)

    page_text = " ".join(soup.get_text(" ", strip=True).split())
    for field in VALIDITY_FIELDS:
        match = re.search(
            rf"{field}\s*[:：]?\s*(失效|已失效|废止|已废止|过期|已过期)",
            page_text,
        )
        if match is not None:
            return PolicyValidity(True, field=field, value=match.group(1))
    return PolicyValidity(False)


def _clean_content_container(container: Tag) -> None:
    for tag in container.find_all(["nav", "aside", "footer", "header"]):
        tag.decompose()
    for tag in list(container.find_all(True)):
        if tag.get("role") == "navigation" or tag.get("aria-hidden") == "true":
            tag.decompose()
    for tag in container.find_all(
        class_=re.compile(
            r"(nav|sidebar|breadcrumb|crumb|access|footer|header|share|toolbar)", re.I
        )
    ):
        tag.decompose()
    for table in container.find_all("table"):
        table_text = table.get_text(" ", strip=True)
        if any(field in table_text for field in VALIDITY_FIELDS):
            table.decompose()


def _find_content_container(soup: BeautifulSoup) -> Tag:
    candidates = [node for selector in CONTENT_SELECTORS for node in soup.select(selector)]
    if not candidates:
        return soup
    return max(candidates, key=lambda node: len(node.get_text(" ", strip=True)))


def _image_source(img: Tag) -> str:
    for attribute in ("data-src", "data-original", "src"):
        value = str(img.get(attribute, "")).strip()
        if value:
            return value
    return ""


def extract_detail_assets(
    html: str,
    page_url: str,
    min_text_chars: int = 150,
    title: str = "",
) -> ExtractedDocument:
    """Inspect policy detail HTML and route between TEXT, IMAGE (VLM), and ATTACHMENT."""
    soup = BeautifulSoup(html, "lxml")
    for tag in soup(["script", "style", "noscript"]):
        tag.decompose()

    container = _find_content_container(soup)
    if container is not soup:
        _clean_content_container(container)
    text = " ".join(container.get_text(" ", strip=True).split())

    attachments: list[str] = []
    for link in container.find_all("a", href=True):
        href = str(link["href"]).strip()
        if href.lower().endswith(ATTACHMENT_SUFFIXES):
            attachments.append(urljoin(page_url, href))

    images: list[str] = []
    for img in container.find_all("img"):
        src = _image_source(img)
        lower = src.lower()
        if not src or src.startswith("data:"):
            continue
        if any(kw in lower for kw in IGNORED_IMAGE_KEYWORDS):
            continue
        images.append(urljoin(page_url, src))

    graphic_title = any(signal in title for signal in GRAPHIC_TITLE_SIGNALS)
    if images and (graphic_title or len(text) < min_text_chars):
        return ExtractedDocument(
            content_type=ContentType.IMAGE,
            plain_text=text,
            media_urls=images,
            needs_vlm=True,
        )

    if len(text) >= min_text_chars:
        return ExtractedDocument(
            content_type=ContentType.TEXT,
            plain_text=text,
            media_urls=attachments,
            needs_vlm=False,
        )

    if attachments:
        return ExtractedDocument(
            content_type=ContentType.ATTACHMENT,
            plain_text=text,
            media_urls=attachments,
            needs_vlm=False,
        )

    return ExtractedDocument(
        content_type=ContentType.TEXT,
        plain_text=text,
        media_urls=[],
        needs_vlm=False,
    )


def _join_text(*parts: str) -> str:
    return "\n\n".join(part.strip() for part in parts if part and part.strip())


def _extract_pdf_text(data: bytes) -> str:
    with pdfplumber.open(io.BytesIO(data)) as pdf:
        return "\n".join(
            (page.extract_text() or "").strip() for page in pdf.pages[:MAX_PDF_PAGES_TO_VLM]
        ).strip()


def _render_pdf_pages(data: bytes) -> list[str]:
    rendered: list[str] = []
    with pdfplumber.open(io.BytesIO(data)) as pdf:
        for page in pdf.pages[:MAX_PDF_PAGES_TO_VLM]:
            image = page.to_image(resolution=144).original
            buffer = io.BytesIO()
            image.save(buffer, format="PNG", optimize=True)
            encoded = base64.b64encode(buffer.getvalue()).decode("ascii")
            rendered.append(f"data:image/png;base64,{encoded}")
    return rendered


def _extract_docx_text(data: bytes) -> str:
    document = Document(io.BytesIO(data))
    parts = [paragraph.text.strip() for paragraph in document.paragraphs if paragraph.text.strip()]
    for table in document.tables:
        for row in table.rows:
            cells = [cell.text.strip() for cell in row.cells if cell.text.strip()]
            if cells:
                parts.append(" | ".join(cells))
    return "\n".join(parts).strip()


class MultimodalExtractor:
    """Download attachments and route short/scanned documents through per-image VLM calls."""

    def __init__(
        self,
        requester: PoliteRequester,
        vlm_client: VLMClient | None = None,
        min_text_chars: int | None = None,
    ) -> None:
        settings = get_settings()
        self._requester = requester
        self._vlm = vlm_client
        self._min_text_chars = min_text_chars or settings.multimodal_min_text_chars

    async def extract(self, html: str, page_url: str, title: str = "") -> ExtractedDocument:
        route = extract_detail_assets(html, page_url, self._min_text_chars, title=title)
        if route.content_type == ContentType.TEXT:
            return route
        if route.content_type == ContentType.IMAGE:
            return await self._extract_images(route, page_url)
        return await self._extract_attachments(route)

    async def _extract_images(
        self,
        route: ExtractedDocument,
        page_url: str,
    ) -> ExtractedDocument:
        if self._vlm is None or not route.media_urls:
            return route
        vlm_inputs: list[str] = []
        for image_url in route.media_urls[:MAX_VLM_IMAGES]:
            try:
                data = await self._requester.fetch_bytes(
                    image_url,
                    max_bytes=MAX_IMAGE_BYTES,
                    referer=page_url,
                )
                mime = mimetypes.guess_type(image_url.split("?", 1)[0])[0] or "image/jpeg"
                if not mime.startswith("image/"):
                    continue
                encoded = base64.b64encode(data).decode("ascii")
                vlm_inputs.append(f"data:{mime};base64,{encoded}")
            except Exception as exc:
                logger.warning(
                    "policy_image_download_failed",
                    url=image_url,
                    error=type(exc).__name__,
                )
        if not vlm_inputs:
            return route
        vlm_text = await self._vlm.extract_text_from_images(vlm_inputs)
        return ExtractedDocument(
            content_type=ContentType.IMAGE,
            plain_text=_join_text(route.plain_text, vlm_text),
            media_urls=route.media_urls,
            needs_vlm=True,
        )

    async def _extract_attachments(self, route: ExtractedDocument) -> ExtractedDocument:
        attachment_texts: list[str] = []
        vlm_inputs: list[str] = []
        for url in route.media_urls[:MAX_ATTACHMENTS]:
            try:
                data = await self._requester.fetch_bytes(url)
                lower_url = url.lower().split("?", 1)[0]
                if lower_url.endswith(".pdf"):
                    text, rendered = await asyncio.to_thread(_pdf_text_and_rendered, data)
                    attachment_texts.append(text)
                    vlm_inputs.extend(rendered)
                elif lower_url.endswith(".docx"):
                    attachment_texts.append(await asyncio.to_thread(_extract_docx_text, data))
            except Exception as exc:
                logger.warning(
                    "attachment_extract_failed",
                    url=url,
                    error=type(exc).__name__,
                )

        combined = _join_text(route.plain_text, *attachment_texts)
        needs_vlm = False
        if vlm_inputs and len(combined) < SCANNED_PDF_MIN_TEXT_CHARS and self._vlm is not None:
            vlm_text = await self._vlm.extract_text_from_images(vlm_inputs)
            combined = _join_text(combined, vlm_text)
            needs_vlm = True
        elif vlm_inputs:
            needs_vlm = True
        return ExtractedDocument(
            content_type=ContentType.ATTACHMENT,
            plain_text=combined,
            media_urls=route.media_urls,
            needs_vlm=needs_vlm,
        )


def _pdf_text_and_rendered(data: bytes) -> tuple[str, list[str]]:
    text = _extract_pdf_text(data)
    if len(text) >= SCANNED_PDF_MIN_TEXT_CHARS:
        return text, []
    return text, _render_pdf_pages(data)

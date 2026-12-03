from __future__ import annotations

from dataclasses import dataclass
from urllib.parse import urljoin

from bs4 import BeautifulSoup

from app.db.models import ContentType

IGNORED_IMAGE_KEYWORDS = ("qrcode", "qr_", "ewm", "logo", "icon", "banner", "share", "weixin")
ATTACHMENT_SUFFIXES = (".pdf", ".docx")


@dataclass(frozen=True)
class ExtractedDocument:
    content_type: ContentType
    plain_text: str
    media_urls: list[str]
    needs_vlm: bool


def extract_detail_assets(
    html: str,
    page_url: str,
    min_text_chars: int = 150,
) -> ExtractedDocument:
    """Inspect policy detail HTML and route between TEXT, IMAGE (VLM), and ATTACHMENT."""
    soup = BeautifulSoup(html, "lxml")
    for tag in soup(["script", "style", "noscript"]):
        tag.decompose()

    text = " ".join(soup.get_text(" ", strip=True).split())

    attachments: list[str] = []
    for link in soup.find_all("a", href=True):
        href = str(link["href"]).strip()
        if href.lower().endswith(ATTACHMENT_SUFFIXES):
            attachments.append(urljoin(page_url, href))

    images: list[str] = []
    for img in soup.find_all("img", src=True):
        src = str(img["src"]).strip()
        lower = src.lower()
        if not src or any(kw in lower for kw in IGNORED_IMAGE_KEYWORDS):
            continue
        images.append(urljoin(page_url, src))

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

    if images:
        return ExtractedDocument(
            content_type=ContentType.IMAGE,
            plain_text=text,
            media_urls=images,
            needs_vlm=True,
        )

    return ExtractedDocument(
        content_type=ContentType.TEXT,
        plain_text=text,
        media_urls=[],
        needs_vlm=False,
    )

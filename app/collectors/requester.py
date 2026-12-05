from __future__ import annotations

import asyncio
import contextlib
from urllib.parse import urlsplit

import httpx
from charset_normalizer import from_bytes

from app.core.config import get_settings

DEFAULT_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
    ),
    "Accept-Language": "zh-CN,zh;q=0.9",
}


class PoliteRequester:
    """Gov-site HTTP client with per-domain warmup, encoding repair, and bounded retries."""

    def __init__(self, timeout: float = 20.0, max_retries: int = 3) -> None:
        settings = get_settings()
        proxy = settings.crawler_proxy or None
        self._client = httpx.AsyncClient(
            headers=DEFAULT_HEADERS,
            timeout=timeout,
            follow_redirects=True,
            proxy=proxy,
        )
        self._max_retries = max_retries
        self._warmed_domains: set[str] = set()

    async def _warmup(self, url: str) -> None:
        parts = urlsplit(url)
        domain = parts.netloc
        if domain in self._warmed_domains:
            return
        home = f"{parts.scheme}://{domain}/"
        with contextlib.suppress(httpx.HTTPError):
            await self._client.get(home)
        self._warmed_domains.add(domain)

    async def fetch_text(self, url: str) -> str:
        await self._warmup(url)
        last_err: Exception | None = None
        for attempt in range(1, self._max_retries + 1):
            try:
                resp = await self._client.get(url)
                if resp.status_code == 404:
                    resp.raise_for_status()
                resp.raise_for_status()
                best = from_bytes(resp.content).best()
                return str(best) if best is not None else resp.text
            except httpx.HTTPError as exc:
                last_err = exc
                if attempt < self._max_retries:
                    await asyncio.sleep(float(attempt))
        raise RuntimeError(f"Failed to fetch {url}: {last_err}")

    async def fetch_bytes(
        self,
        url: str,
        max_bytes: int = 25_000_000,
        referer: str | None = None,
    ) -> bytes:
        await self._warmup(url)
        last_err: Exception | None = None
        for attempt in range(1, self._max_retries + 1):
            try:
                headers = {"Referer": referer} if referer else None
                resp = await self._client.get(url, headers=headers)
                resp.raise_for_status()
                if len(resp.content) > max_bytes:
                    raise ValueError(f"Response for {url} exceeds {max_bytes} bytes")
                return resp.content
            except (httpx.HTTPError, ValueError) as exc:
                last_err = exc
                if attempt < self._max_retries:
                    await asyncio.sleep(float(attempt))
        raise RuntimeError(f"Failed to fetch bytes from {url}: {last_err}")

    async def close(self) -> None:
        await self._client.aclose()

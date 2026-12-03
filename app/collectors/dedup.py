from __future__ import annotations

import hashlib
import re
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

VOLATILE_QUERY_PARAMS = {"_t", "t", "timestamp", "jsessionid", "spm", "from"}


def normalize_url(url: str) -> str:
    parts = urlsplit(url.strip())
    kept_query = [
        (k, v)
        for k, v in parse_qsl(parts.query, keep_blank_values=False)
        if k.lower() not in VOLATILE_QUERY_PARAMS and not k.lower().startswith("utm_")
    ]
    kept_query.sort()
    normalized = urlunsplit(
        (
            parts.scheme.lower() or "https",
            parts.netloc.lower(),
            parts.path.rstrip("/") or "/",
            urlencode(kept_query),
            "",
        )
    )
    return normalized


def compute_url_hash(url: str) -> str:
    return hashlib.md5(normalize_url(url).encode("utf-8")).hexdigest()


def compute_dedup_key(title: str, city: str = "青岛") -> str:
    cleaned = re.sub(r"[\s\u3000【】\[\]()（）《》“”'·—\-:：,，。；;!?！？]+", "", title)
    fingerprint = hashlib.sha1(cleaned.lower().encode("utf-8")).hexdigest()[:24]
    return f"{city}:{fingerprint}"


def compute_content_hash(content: str) -> str:
    normalized = re.sub(r"\s+", " ", content).strip()
    return hashlib.sha256(normalized.encode("utf-8")).hexdigest()

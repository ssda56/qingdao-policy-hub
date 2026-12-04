from __future__ import annotations

import hashlib
import re
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

VOLATILE_QUERY_PARAMS = {"_t", "t", "timestamp", "jsessionid", "spm", "from"}

BATCH_MARKER_RE = re.compile(
    r"(?P<open>[（(【\[])?\s*"
    r"(?P<label>(?:(?:\d{4})\s*年\s*)?(?:第\s*)?(?:\d+|[零〇一二两三四五六七八九十百千]+)\s*(?:批次|批|期))"
    r"\s*(?P<close>[）)】\]])?"
)
CHINESE_DIGITS = {
    "零": 0,
    "〇": 0,
    "一": 1,
    "二": 2,
    "两": 2,
    "三": 3,
    "四": 4,
    "五": 5,
    "六": 6,
    "七": 7,
    "八": 8,
    "九": 9,
}
CHINESE_UNITS = {"十": 10, "百": 100, "千": 1000}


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


def _chinese_number_to_int(value: str) -> int | None:
    total = 0
    section = 0
    number = 0
    for char in value:
        if char in CHINESE_DIGITS:
            number = CHINESE_DIGITS[char]
        elif char in CHINESE_UNITS:
            unit = CHINESE_UNITS[char]
            if number == 0:
                number = 1
            section += number * unit
            number = 0
        else:
            return None
    total += section + number
    return total if total > 0 else None


def extract_batch_number(batch_label: str | None) -> int | None:
    """Extract a numeric batch/period index for deterministic latest-batch ordering."""
    if not batch_label:
        return None
    match = re.search(
        r"第\s*(\d+|[零〇一二两三四五六七八九十百千]+)\s*(?:批次|批|期)",
        batch_label,
    )
    if match is None:
        match = re.search(
            r"(?:\d{4}\s*年\s*)?(\d+|[零〇一二两三四五六七八九十百千]+)\s*(?:批次|批|期)",
            batch_label,
        )
    if match is None:
        return None
    value = match.group(1)
    if value.isdigit():
        return int(value)
    return _chinese_number_to_int(value)


def extract_policy_series(title: str) -> tuple[str, str, str | None]:
    """Split a policy title into its stable series title, series key and batch label."""
    original = " ".join(title.split()).strip()
    matches = list(BATCH_MARKER_RE.finditer(original))
    if not matches:
        return original, compute_dedup_key(original), None
    first = matches[0]
    series_title = BATCH_MARKER_RE.sub("", original)
    series_title = re.sub(r"\s+", " ", series_title).strip(" \t-—–·:：,，。；;")
    if not series_title:
        series_title = original
    batch_label = " ".join(first.group("label").split())
    return series_title, compute_dedup_key(series_title), batch_label


def compute_content_hash(content: str) -> str:
    normalized = re.sub(r"\s+", " ", content).strip()
    return hashlib.sha256(normalized.encode("utf-8")).hexdigest()

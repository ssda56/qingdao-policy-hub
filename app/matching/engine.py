from __future__ import annotations

from dataclasses import asdict, dataclass
from datetime import datetime
from typing import Any

from cachetools import TTLCache
from pydantic import BaseModel, Field

from app.ai.schemas import EDUCATION_RANK_MAP, EducationLevel, EmploymentStatus, PolicyCategory
from app.collectors.dedup import extract_batch_number, extract_policy_series
from app.core.config import get_settings


class QuestionnaireInput(BaseModel):
    education: EducationLevel
    graduation_years: int = Field(ge=0, le=30)
    employment_status: EmploymentStatus
    social_security_months: int = Field(ge=0, le=600)
    has_qingdao_hukou: bool
    has_no_local_housing: bool
    age: int = Field(ge=16, le=70)
    categories: list[PolicyCategory] = Field(default_factory=list)


@dataclass(frozen=True)
class PublishedPolicySnapshot:
    policy_id: int
    title: str
    original_url: str
    category: str
    one_line_summary: str
    benefits: str
    hard_requirements: list[str]
    apply_process: str
    precautions: list[str]
    min_education_rank: int | None
    max_graduation_years: int | None
    allowed_statuses: list[str]
    min_ss_months: int
    req_hukou: bool
    req_no_housing: bool
    max_age: int | None
    published_at: datetime | None = None
    deadline_at: datetime | None = None


def policy_matches_user(policy: PublishedPolicySnapshot, user: QuestionnaireInput) -> bool:
    user_edu_rank = EDUCATION_RANK_MAP[user.education]
    if policy.min_education_rank is not None and user_edu_rank < policy.min_education_rank:
        return False
    if (
        policy.max_graduation_years is not None
        and user.graduation_years > policy.max_graduation_years
    ):
        return False
    if policy.allowed_statuses and user.employment_status not in policy.allowed_statuses:
        return False
    if user.social_security_months < policy.min_ss_months:
        return False
    if policy.req_hukou and not user.has_qingdao_hukou:
        return False
    if policy.req_no_housing and not user.has_no_local_housing:
        return False
    if policy.max_age is not None and user.age > policy.max_age:
        return False
    return not (user.categories and policy.category not in user.categories)


_settings = get_settings()
published_policy_cache: TTLCache[str, list[PublishedPolicySnapshot]] = TTLCache(
    maxsize=_settings.cache_maxsize,
    ttl=_settings.cache_ttl_seconds,
)


def _snapshot_sort_key(
    snapshot: PublishedPolicySnapshot,
    batch_number: int | None,
) -> tuple[datetime, int, int]:
    return (
        snapshot.published_at or datetime.min,
        batch_number if batch_number is not None else -1,
        snapshot.policy_id,
    )


def aggregate_published_policies(
    snapshots: list[PublishedPolicySnapshot],
) -> list[dict[str, Any]]:
    """Collapse matched batches into one card with other_batches history."""
    groups: dict[str, list[tuple[PublishedPolicySnapshot, str, str | None, int | None]]] = {}
    for snapshot in snapshots:
        series_title, series_key, batch_label = extract_policy_series(snapshot.title)
        batch_number = extract_batch_number(batch_label)
        groups.setdefault(series_key, []).append(
            (snapshot, series_title, batch_label, batch_number)
        )

    cards: list[tuple[tuple[datetime, int, int], dict[str, Any]]] = []
    for series_key, entries in groups.items():
        entries.sort(
            key=lambda entry: _snapshot_sort_key(entry[0], entry[3]),
            reverse=True,
        )
        primary, series_title, batch_label, batch_number = entries[0]
        payload = asdict(primary)
        payload.update(
            {
                "series_key": series_key,
                "series_title": series_title,
                "batch_label": batch_label,
                "batch_count": len(entries),
                "other_batches": [
                    {
                        "policy_id": snapshot.policy_id,
                        "title": snapshot.title,
                        "batch_label": label,
                        "published_at": snapshot.published_at,
                        "deadline_at": snapshot.deadline_at,
                        "original_url": snapshot.original_url,
                    }
                    for snapshot, _title, label, _number in entries[1:]
                ],
            }
        )
        cards.append((_snapshot_sort_key(primary, batch_number), payload))
    cards.sort(key=lambda item: item[0], reverse=True)
    return [payload for _key, payload in cards]


def invalidate_policy_cache() -> None:
    published_policy_cache.clear()

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime

from cachetools import TTLCache
from pydantic import BaseModel, Field

from app.ai.schemas import EDUCATION_RANK_MAP, EducationLevel, EmploymentStatus, PolicyCategory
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


def invalidate_policy_cache() -> None:
    published_policy_cache.clear()

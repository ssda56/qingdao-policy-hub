from __future__ import annotations

from datetime import date
from typing import Literal

from pydantic import BaseModel, Field

PolicyCategory = Literal[
    "employment",
    "entrepreneurship",
    "housing_subsidy",
    "rental_housing",
]

EducationLevel = Literal["associate", "bachelor", "master", "doctor"]

EmploymentStatus = Literal[
    "student",
    "job_seeking",
    "employed",
    "entrepreneur",
    "flexible_self_employed",
]

EDUCATION_RANK_MAP: dict[EducationLevel, int] = {
    "associate": 1,
    "bachelor": 2,
    "master": 3,
    "doctor": 4,
}


class InterpretationSections(BaseModel):
    one_line_summary: str = Field(min_length=5, max_length=300)
    benefits: str = Field(min_length=2, max_length=1000)
    hard_requirements: list[str] = Field(min_length=1)
    apply_process: str = Field(min_length=2, max_length=1500)
    precautions: list[str] = Field(default_factory=list)


class MatchingRules(BaseModel):
    min_education: EducationLevel | None = None
    max_graduation_years: int | None = Field(default=None, ge=0, le=20)
    allowed_statuses: list[EmploymentStatus] = Field(default_factory=list)
    min_social_security_months: int = Field(default=0, ge=0, le=60)
    requires_qingdao_hukou: bool = False
    requires_no_local_housing: bool = False
    max_age: int | None = Field(default=None, ge=18, le=65)


class DeepSeekPolicyOutput(BaseModel):
    is_valid_youth_policy: bool
    policy_category: PolicyCategory
    interpretation: InterpretationSections
    matching_rules: MatchingRules
    confidence_score: float = Field(ge=0.0, le=1.0)
    deadline_date: date | None = None

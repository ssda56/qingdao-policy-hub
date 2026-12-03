import pytest
from pydantic import ValidationError

from app.ai.schemas import DeepSeekPolicyOutput


def test_deepseek_schema_accepts_valid_payload() -> None:
    data = {
        "is_valid_youth_policy": True,
        "policy_category": "housing_subsidy",
        "interpretation": {
            "one_line_summary": "毕业3年内本科及以上在青就业落户可申领住房补贴。",
            "benefits": "本科500元/月，最长36个月。",
            "hard_requirements": ["全日制本科及以上", "青岛户籍"],
            "apply_process": "登录青岛人才网申报。",
            "precautions": ["需正常缴纳城镇职工社保"],
        },
        "matching_rules": {
            "min_education": "bachelor",
            "max_graduation_years": 3,
            "allowed_statuses": ["employed", "entrepreneur"],
            "min_social_security_months": 1,
            "requires_qingdao_hukou": True,
            "requires_no_local_housing": False,
            "max_age": None,
        },
        "confidence_score": 0.92,
    }
    parsed = DeepSeekPolicyOutput.model_validate(data)
    assert parsed.policy_category == "housing_subsidy"


def test_deepseek_schema_rejects_invalid_category() -> None:
    with pytest.raises(ValidationError):
        DeepSeekPolicyOutput.model_validate(
            {
                "is_valid_youth_policy": True,
                "policy_category": "unknown_category",
                "interpretation": {
                    "one_line_summary": "测试政策摘要内容。",
                    "benefits": "1000元",
                    "hard_requirements": ["本科"],
                    "apply_process": "线上申报",
                    "precautions": [],
                },
                "matching_rules": {},
                "confidence_score": 0.5,
            }
        )

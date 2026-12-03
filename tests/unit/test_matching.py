from app.matching.engine import (
    PublishedPolicySnapshot,
    QuestionnaireInput,
    policy_matches_user,
)


def _sample_policy() -> PublishedPolicySnapshot:
    return PublishedPolicySnapshot(
        policy_id=1,
        title="青岛市高校毕业生住房补贴",
        original_url="http://www.qingdao.gov.cn/example",
        category="housing_subsidy",
        one_line_summary="毕业3年内本科及以上在青就业落户可申领住房补贴",
        benefits="本科500元/月、硕士800元/月、博士1200元/月",
        hard_requirements=["全日制本科及以上", "毕业3年内", "青岛市户籍"],
        apply_process="登录青岛人才网在线申领",
        precautions=["需激活社保卡金融账户"],
        min_education_rank=2,
        max_graduation_years=3,
        allowed_statuses=["employed", "entrepreneur"],
        min_ss_months=1,
        req_hukou=True,
        req_no_housing=False,
        max_age=None,
    )


def test_matching_happy_path() -> None:
    user = QuestionnaireInput(
        education="bachelor",
        graduation_years=1,
        employment_status="employed",
        social_security_months=3,
        has_qingdao_hukou=True,
        has_no_local_housing=True,
        age=23,
        categories=["housing_subsidy"],
    )
    assert policy_matches_user(_sample_policy(), user) is True


def test_matching_rejects_missing_hukou_or_low_education() -> None:
    no_hukou = QuestionnaireInput(
        education="bachelor",
        graduation_years=1,
        employment_status="employed",
        social_security_months=3,
        has_qingdao_hukou=False,
        has_no_local_housing=True,
        age=23,
    )
    assert policy_matches_user(_sample_policy(), no_hukou) is False

    associate = no_hukou.model_copy(update={"has_qingdao_hukou": True, "education": "associate"})
    assert policy_matches_user(_sample_policy(), associate) is False

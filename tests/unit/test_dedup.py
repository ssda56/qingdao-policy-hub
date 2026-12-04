from app.collectors.dedup import (
    compute_content_hash,
    compute_dedup_key,
    compute_url_hash,
    extract_batch_number,
    extract_policy_series,
    normalize_url,
)


def test_normalize_url_strips_volatile_params() -> None:
    u1 = "https://www.qingdao.gov.cn/a/b/?id=10&utm_source=wechat&_t=12345"
    u2 = "https://www.qingdao.gov.cn/a/b?id=10"
    assert normalize_url(u1) == normalize_url(u2)
    assert compute_url_hash(u1) == compute_url_hash(u2)


def test_dedup_key_ignores_punctuation() -> None:
    k1 = compute_dedup_key("【公告】青岛市高校毕业生住房补贴申领指南")
    k2 = compute_dedup_key("公告 青岛市高校毕业生住房补贴申领指南")
    assert k1 == k2


def test_content_hash_normalizes_whitespace() -> None:
    assert compute_content_hash("青岛  住房\n补贴") == compute_content_hash("青岛 住房 补贴")


def test_extract_policy_series_chinese_batch() -> None:
    first = extract_policy_series("青岛市高校毕业生免租金住宿保障房源情况公告（2026年第四十五批）")
    second = extract_policy_series("青岛市高校毕业生免租金住宿保障房源情况公告（2026年第四十四批）")
    assert first[0] == second[0] == "青岛市高校毕业生免租金住宿保障房源情况公告"
    assert first[1] == second[1]
    assert first[2] == "2026年第四十五批"
    assert extract_batch_number(first[2]) == 45


def test_extract_policy_series_arabic_batch_and_period() -> None:
    batch = extract_policy_series("关于人才住房配租的公告（第17批）")
    period = extract_policy_series("青岛市青年人才政策实施细则（2026年第2期）")
    assert batch[0] == "关于人才住房配租的公告"
    assert batch[2] == "第17批"
    assert extract_batch_number(batch[2]) == 17
    assert period[0] == "青岛市青年人才政策实施细则"
    assert period[2] == "2026年第2期"
    assert extract_batch_number(period[2]) == 2


def test_extract_policy_series_non_batch_returns_self() -> None:
    title = "青岛市青年人才住房政策"
    series_title, series_key, batch_label = extract_policy_series(title)
    assert series_title == title
    assert series_key
    assert batch_label is None

from app.collectors.dedup import (
    compute_content_hash,
    compute_dedup_key,
    compute_url_hash,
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

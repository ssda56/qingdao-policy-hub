from __future__ import annotations

from functools import lru_cache
from typing import Any

from pydantic_settings import BaseSettings, SettingsConfigDict
from sqlalchemy.engine import URL


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    app_env: str = "development"
    app_host: str = "0.0.0.0"
    app_port: int = 8000
    app_domain: str = "localhost"
    cache_ttl_seconds: int = 300
    cache_maxsize: int = 256

    # Hong Kong MySQL 8.4 LTS (split fields so special characters in passwords never break URLs)
    db_host: str = "127.0.0.1"
    db_port: int = 3306
    db_user: str = "root"
    db_password: str = ""
    db_name: str = "qingdao_policy_dev"
    db_use_ssl: bool = False

    # DeepSeek text model
    deepseek_base_url: str = "https://api.deepseek.com/v1"
    deepseek_api_key: str = ""
    deepseek_model: str = "deepseek-chat"
    deepseek_timeout_seconds: float = 45.0

    # OpenAI-compatible VLM abstraction
    vlm_base_url: str = ""
    vlm_api_key: str = ""
    vlm_model: str = ""
    vlm_timeout_seconds: float = 60.0
    vlm_max_concurrency: int = 3
    multimodal_min_text_chars: int = 150
    collector_max_pages: int = 3
    collector_keywords: str = (
        "青年,高校,毕业生,就业,创业,住房补贴,人才住房,租赁住房,住房租赁,"
        "保障性住房,公共租赁住房,配租,配售,免租金,博士后,人才引进,"
        "高层次人才,青年人才,人才补贴,安家费,实习补贴"
    )
    collector_excluded_keywords: str = (
        "评审,采购,成交,废标,招标,培训项目,情况表,名单,选房,排序,公示,"
        "建筑,工程,消防,垃圾,厕所,防水,房地产,征求意见,通报,规划,施工,监理,设计,"
        "清理结果,劳动关系,社会培训评价,职业技能等级认定,事业单位,工伤,扶贫,"
        "乡村振兴,技能乡村,人力资源服务行业,工业互联网,企业技能人才,点对点,"
        "疫情,乡村人才,招聘,公务员,调研,需求征集,服务进高校,多子女"
    )

    # Bounded DeepSeek concurrency for incremental AI interpretation
    pipeline_ai_concurrency: int = 3

    # Admin JWT auth
    admin_username: str = "admin"
    admin_password_hash: str = ""
    jwt_secret_key: str = "dev-only-change-me"
    jwt_expire_minutes: int = 120

    # SMTP
    smtp_host: str = ""
    smtp_port: int = 465
    smtp_user: str = ""
    smtp_password: str = ""
    smtp_from_name: str = "青岛青年政策通"
    unsubscribe_secret_key: str = "dev-only-change-me"

    crawler_proxy: str = ""

    @property
    def database_url(self) -> URL:
        return URL.create(
            drivername="mysql+asyncmy",
            username=self.db_user,
            password=self.db_password,
            host=self.db_host,
            port=self.db_port,
            database=self.db_name,
            query={"charset": "utf8mb4"},
        )

    @property
    def db_connect_args(self) -> dict[str, Any]:
        if self.db_use_ssl:
            return {"ssl": True}
        return {}


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()

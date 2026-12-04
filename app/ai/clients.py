from __future__ import annotations

import asyncio
import json
import re
from typing import Any

import structlog
from openai import APIStatusError, AsyncOpenAI
from openai.types.chat import ChatCompletionContentPartParam, ChatCompletionMessageParam
from pydantic import ValidationError

from app.ai.schemas import DeepSeekPolicyOutput
from app.core.config import get_settings

logger = structlog.get_logger(__name__)

MAX_VLM_IMAGES = 8
JSON_FENCE_RE = re.compile(
    r"^\s*\x60\x60\x60(?:json)?\s*(.*?)\s*\x60\x60\x60\s*$",
    re.DOTALL | re.IGNORECASE,
)

DEEPSEEK_SYSTEM_PROMPT = (
    "你是青岛市青年就业与安居政策解析专家。"
    "请严格依据给定政策正文输出一个合法 JSON 对象，不要编造原文未提及的补贴金额或门槛。"
    "只输出 JSON，不要 Markdown、解释文字或代码块。字段必须为："
    '{"is_valid_youth_policy": boolean, '
    '"policy_category": '
    '"employment"|"entrepreneurship"|"housing_subsidy"|"rental_housing", '
    '"interpretation": {"one_line_summary": string, "benefits": string, '
    '"hard_requirements": string[], "apply_process": string, "precautions": string[]}, '
    '"matching_rules": {"min_education": '
    '"associate"|"bachelor"|"master"|"doctor"|null, '
    '"max_graduation_years": integer|null, '
    '"allowed_statuses": ["student"|"job_seeking"|"employed"|'
    '"entrepreneur"|"flexible_self_employed"], '
    '"min_social_security_months": integer, "requires_qingdao_hukou": boolean, '
    '"requires_no_local_housing": boolean, "max_age": integer|null}, '
    '"confidence_score": number between 0 and 1, '
    '"deadline_date": "YYYY-MM-DD"|null（仅当正文有明确截止日期或活动结束月份时填写，否则 null）}'
)

DEEPSEEK_JSON_INSTRUCTION = (
    "上游接口可能不支持 response_format，请务必在提示词约束下只返回一个 JSON 对象，"
    "不得返回 Markdown 代码块或其他文本。"
)


def strip_json_fence(payload: str) -> str:
    """Return the JSON body when an upstream model wraps it in a Markdown code fence."""
    text = payload.strip()
    match = JSON_FENCE_RE.match(text)
    if match:
        return match.group(1).strip()
    return text


def _json_mode_unsupported(exc: APIStatusError) -> bool:
    """Treat 400/422 from relay gateways as a signal to retry without response_format."""
    status_code = getattr(exc, "status_code", None)
    return status_code in {400, 422}


class VLMClient:
    """OpenAI-compatible VLM client; each image is a separate single-image request."""

    def __init__(
        self,
        client: AsyncOpenAI | None = None,
        model: str | None = None,
        max_concurrency: int | None = None,
    ) -> None:
        settings = get_settings()
        self._model = model or settings.vlm_model
        self._max_concurrency = max(1, max_concurrency or settings.vlm_max_concurrency)
        self._client = client or AsyncOpenAI(
            api_key=settings.vlm_api_key or "unset",
            base_url=settings.vlm_base_url or None,
            timeout=settings.vlm_timeout_seconds,
        )

    @property
    def model_name(self) -> str:
        return self._model

    async def _extract_one(self, image_url: str, semaphore: asyncio.Semaphore) -> str:
        if not self._model:
            raise ValueError("VLM_MODEL is not configured")
        content: list[ChatCompletionContentPartParam] = [
            {
                "type": "text",
                "text": (
                    "请完整提取这张政策图片中的全部文字、表格、补贴标准、"
                    "申请条件与办理入口，输出结构化 Markdown。"
                ),
            },
            {"type": "image_url", "image_url": {"url": image_url}},
        ]
        messages: list[ChatCompletionMessageParam] = [{"role": "user", "content": content}]
        async with semaphore:
            resp = await self._client.chat.completions.create(
                model=self._model,
                messages=messages,
                temperature=0.0,
            )
        return (resp.choices[0].message.content or "").strip()

    async def extract_text_from_images(self, image_urls: list[str]) -> str:
        urls = [url for url in image_urls if url][:MAX_VLM_IMAGES]
        if not urls:
            return ""
        semaphore = asyncio.Semaphore(self._max_concurrency)
        parts = await asyncio.gather(
            *(self._extract_one(url, semaphore) for url in urls),
        )
        return "\n\n".join(part for part in parts if part)


class DeepSeekClient:
    """DeepSeek interpreter with fenced-JSON tolerance and bounded validation retries."""

    def __init__(
        self,
        max_validation_retries: int = 2,
        client: AsyncOpenAI | None = None,
    ) -> None:
        settings = get_settings()
        self._model = settings.deepseek_model
        self._max_retries = max(0, max_validation_retries)
        self._client = client or AsyncOpenAI(
            api_key=settings.deepseek_api_key or "unset",
            base_url=settings.deepseek_base_url,
            timeout=settings.deepseek_timeout_seconds,
        )

    @property
    def model_name(self) -> str:
        return self._model

    async def _request(
        self,
        messages: list[ChatCompletionMessageParam],
        json_mode: bool,
    ) -> str:
        kwargs: dict[str, Any] = {
            "model": self._model,
            "messages": messages,
            "temperature": 0.1,
        }
        if json_mode:
            kwargs["response_format"] = {"type": "json_object"}
        resp = await self._client.chat.completions.create(**kwargs)
        return (resp.choices[0].message.content or "").strip()

    async def interpret_policy(self, title: str, raw_content: str) -> DeepSeekPolicyOutput:
        messages: list[ChatCompletionMessageParam] = [
            {"role": "system", "content": DEEPSEEK_SYSTEM_PROMPT},
            {
                "role": "user",
                "content": f"标题：{title}\n\n正文：\n{raw_content[:12000]}",
            },
        ]
        json_mode = True
        last_error: Exception | None = None
        for _ in range(self._max_retries + 1):
            try:
                payload = await self._request(messages, json_mode)
            except APIStatusError as exc:
                if json_mode and _json_mode_unsupported(exc):
                    logger.warning(
                        "deepseek_json_mode_unsupported",
                        model=self._model,
                        fallback="prompt_json",
                    )
                    json_mode = False
                    messages = [
                        {
                            "role": "system",
                            "content": f"{DEEPSEEK_SYSTEM_PROMPT}\n{DEEPSEEK_JSON_INSTRUCTION}",
                        },
                        messages[1],
                    ]
                    continue
                raise
            try:
                parsed = json.loads(strip_json_fence(payload))
                return DeepSeekPolicyOutput.model_validate(parsed)
            except (json.JSONDecodeError, TypeError, ValidationError) as exc:
                last_error = exc
                messages.append({"role": "assistant", "content": payload})
                messages.append(
                    {
                        "role": "user",
                        "content": (
                            "上一次输出未通过 JSON/Pydantic 校验，请修复后再次仅输出合法 JSON："
                            f"{str(exc)[:2000]}"
                        ),
                    }
                )
        raise ValueError(
            f"DeepSeek structured output failed validation: {last_error}"
        ) from last_error

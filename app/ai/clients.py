from __future__ import annotations

import json

from openai import AsyncOpenAI
from openai.types.chat import ChatCompletionContentPartParam, ChatCompletionMessageParam
from pydantic import ValidationError

from app.ai.schemas import DeepSeekPolicyOutput
from app.core.config import get_settings

DEEPSEEK_SYSTEM_PROMPT = (
    "你是青岛市青年就业与安居政策解析专家。"
    "请严格依据给定政策正文输出合法 JSON，不要编造原文未提及的补贴金额或门槛。"
)


class VLMClient:
    """OpenAI-compatible Vision Language Model client for infographic/scanned policy text."""

    def __init__(self) -> None:
        settings = get_settings()
        self._model = settings.vlm_model
        self._client = AsyncOpenAI(
            api_key=settings.vlm_api_key or "unset",
            base_url=settings.vlm_base_url or None,
            timeout=settings.vlm_timeout_seconds,
        )

    async def extract_text_from_images(self, image_urls: list[str]) -> str:
        content: list[ChatCompletionContentPartParam] = [
            {
                "type": "text",
                "text": (
                    "请完整提取以下政策图片中的全部文字、表格、补贴标准、"
                    "申请条件与办理入口，输出结构化 Markdown。"
                ),
            }
        ]
        for url in image_urls[:8]:
            content.append({"type": "image_url", "image_url": {"url": url}})

        messages: list[ChatCompletionMessageParam] = [{"role": "user", "content": content}]
        resp = await self._client.chat.completions.create(
            model=self._model,
            messages=messages,
            temperature=0.0,
        )
        return (resp.choices[0].message.content or "").strip()


class DeepSeekClient:
    """DeepSeek structured policy interpreter with Pydantic v2 validation and bounded retries."""

    def __init__(self, max_validation_retries: int = 2) -> None:
        settings = get_settings()
        self._model = settings.deepseek_model
        self._max_retries = max_validation_retries
        self._client = AsyncOpenAI(
            api_key=settings.deepseek_api_key or "unset",
            base_url=settings.deepseek_base_url,
            timeout=settings.deepseek_timeout_seconds,
        )

    async def interpret_policy(self, title: str, raw_content: str) -> DeepSeekPolicyOutput:
        messages: list[ChatCompletionMessageParam] = [
            {"role": "system", "content": DEEPSEEK_SYSTEM_PROMPT},
            {
                "role": "user",
                "content": f"标题：{title}\n\n正文：\n{raw_content[:12000]}",
            },
        ]
        last_error: Exception | None = None
        for _ in range(self._max_retries + 1):
            resp = await self._client.chat.completions.create(
                model=self._model,
                messages=messages,
                response_format={"type": "json_object"},
                temperature=0.1,
            )
            payload = (resp.choices[0].message.content or "").strip()
            try:
                return DeepSeekPolicyOutput.model_validate(json.loads(payload))
            except (json.JSONDecodeError, ValidationError) as exc:
                last_error = exc
                messages.append({"role": "assistant", "content": payload})
                messages.append(
                    {
                        "role": "user",
                        "content": (
                            f"上一次输出的 JSON 校验失败，请修复后重新仅输出合法 JSON：{exc}"
                        ),
                    }
                )
        raise ValueError(f"DeepSeek structured output failed validation: {last_error}")

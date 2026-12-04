from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace

import httpx
import pytest
from openai import APIStatusError

from app.ai.clients import DeepSeekClient, VLMClient, strip_json_fence

VALID_PAYLOAD = {
    "is_valid_youth_policy": True,
    "policy_category": "housing_subsidy",
    "interpretation": {
        "one_line_summary": "毕业3年内本科及以上在青就业可申领住房补贴。",
        "benefits": "本科500元/月，最长36个月。",
        "hard_requirements": ["全日制本科及以上", "青岛户籍"],
        "apply_process": "登录青岛人才网申报。",
        "precautions": ["需正常缴纳社保"],
    },
    "matching_rules": {
        "min_education": "bachelor",
        "max_graduation_years": 3,
        "allowed_statuses": ["employed"],
        "min_social_security_months": 1,
        "requires_qingdao_hukou": True,
        "requires_no_local_housing": False,
        "max_age": None,
    },
    "confidence_score": 0.9,
}


class FakeCompletions:
    def __init__(self, responses: list[str | Exception]) -> None:
        self.responses = responses
        self.calls: list[dict[str, object]] = []
        self.active = 0
        self.max_active = 0

    async def create(self, **kwargs: object) -> object:
        self.calls.append(kwargs)
        self.active += 1
        self.max_active = max(self.max_active, self.active)
        await asyncio.sleep(0.01)
        self.active -= 1
        response = self.responses.pop(0)
        if isinstance(response, Exception):
            raise response
        return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=response))])


class FakeOpenAI:
    def __init__(self, responses: list[str | Exception]) -> None:
        self.chat = SimpleNamespace(completions=FakeCompletions(responses))

    @property
    def calls(self) -> list[dict[str, object]]:
        return self.chat.completions.calls


@pytest.mark.asyncio
async def test_vlm_calls_once_per_image_and_preserves_order() -> None:
    fake = FakeOpenAI(["图一文字", "图二文字", "图三文字"])
    client = VLMClient(client=fake, model="qwen-vl-ocr", max_concurrency=2)
    result = await client.extract_text_from_images(
        ["https://a/1.png", "https://a/2.png", "https://a/3.png"]
    )
    assert result == "图一文字\n\n图二文字\n\n图三文字"
    assert len(fake.calls) == 3
    assert fake.chat.completions.max_active <= 2
    expected_urls = ["https://a/1.png", "https://a/2.png", "https://a/3.png"]
    for call, expected_url in zip(fake.calls, expected_urls, strict=True):
        content = call["messages"][0]["content"]  # type: ignore[index]
        image_parts = [part for part in content if part["type"] == "image_url"]
        assert len(image_parts) == 1
        assert image_parts[0]["image_url"]["url"] == expected_url


@pytest.mark.asyncio
async def test_deepseek_strips_json_fence() -> None:
    fake = FakeOpenAI([f"```json\n{json.dumps(VALID_PAYLOAD, ensure_ascii=False)}\n```"])
    client = DeepSeekClient(client=fake)
    output = await client.interpret_policy("标题", "正文")
    assert output.policy_category == "housing_subsidy"


def test_strip_json_fence_keeps_plain_json() -> None:
    assert strip_json_fence('{"a": 1}') == '{"a": 1}'


def _bad_request() -> APIStatusError:
    request = httpx.Request("POST", "https://relay.example/v1/chat/completions")
    response = httpx.Response(
        400,
        request=request,
        json={"error": {"message": "response_format is unsupported"}},
    )
    return APIStatusError("response_format is unsupported", response=response, body=None)


@pytest.mark.asyncio
async def test_deepseek_falls_back_when_json_mode_is_unsupported() -> None:
    fake = FakeOpenAI([_bad_request(), json.dumps(VALID_PAYLOAD, ensure_ascii=False)])
    client = DeepSeekClient(client=fake)
    output = await client.interpret_policy("标题", "正文")
    assert output.confidence_score == 0.9
    assert len(fake.calls) == 2
    assert "response_format" in fake.calls[0]
    assert "response_format" not in fake.calls[1]


@pytest.mark.asyncio
async def test_deepseek_retries_validation_error_then_succeeds() -> None:
    fake = FakeOpenAI(["not-json", json.dumps(VALID_PAYLOAD, ensure_ascii=False)])
    client = DeepSeekClient(client=fake, max_validation_retries=2)
    output = await client.interpret_policy("标题", "正文")
    assert output.is_valid_youth_policy is True
    assert len(fake.calls) == 2
    second_messages = fake.calls[1]["messages"]  # type: ignore[assignment]
    assert any(
        "未通过 JSON/Pydantic 校验" in str(message.get("content")) for message in second_messages
    )

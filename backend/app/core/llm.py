"""对话模型客户端：OpenAI 兼容 /chat/completions（默认 DeepSeek，可换任意兼容端点）。"""

from __future__ import annotations

import time
from dataclasses import dataclass, field

import httpx

from app.core.config import settings


class LLMError(RuntimeError):
    pass


@dataclass
class LLMResponse:
    content: str
    usage: dict = field(default_factory=dict)
    latency_ms: float = 0.0


class LLMClient:
    def __init__(
        self,
        base_url: str | None = None,
        api_key: str | None = None,
        model: str | None = None,
        timeout: float | None = None,
    ) -> None:
        self.base_url = (base_url or settings.llm_base_url).rstrip("/")
        self.api_key = settings.llm_api_key if api_key is None else api_key
        self.model = model or settings.llm_model
        self.timeout = timeout or 120.0

    @property
    def configured(self) -> bool:
        return bool(self.api_key)

    def chat(
        self,
        messages: list[dict],
        *,
        temperature: float = 0.0,
        max_tokens: int = 1800,
        json_mode: bool = True,
    ) -> LLMResponse:
        if not self.configured:
            raise LLMError("未配置 LLM_API_KEY")
        started = time.perf_counter()
        payload: dict = {
            "model": self.model,
            "messages": messages,
            "temperature": temperature,
            "max_tokens": max_tokens,
        }
        if json_mode:
            payload["response_format"] = {"type": "json_object"}
        headers = {"Authorization": f"Bearer {self.api_key}", "Content-Type": "application/json"}
        try:
            resp = httpx.post(
                f"{self.base_url}/chat/completions", json=payload, headers=headers, timeout=self.timeout
            )
            if resp.status_code == 400 and json_mode:
                # 部分兼容端点不认 response_format，去掉后重试一次
                payload.pop("response_format", None)
                resp = httpx.post(
                    f"{self.base_url}/chat/completions", json=payload, headers=headers, timeout=self.timeout
                )
            resp.raise_for_status()
            data = resp.json()
        except httpx.HTTPStatusError as e:  # pragma: no cover - 网络分支
            raise LLMError(f"LLM 接口返回 {e.response.status_code}: {e.response.text[:200]}") from e
        except Exception as e:  # pragma: no cover - 网络分支
            raise LLMError(f"LLM 请求失败：{e}") from e
        choices = data.get("choices") or []
        if not choices:
            raise LLMError("LLM 返回为空")
        content = (choices[0].get("message") or {}).get("content") or ""
        return LLMResponse(
            content=content,
            usage=data.get("usage") or {},
            latency_ms=round((time.perf_counter() - started) * 1000, 1),
        )


_default_client: LLMClient | None = None


def get_llm_client() -> LLMClient:
    global _default_client
    if _default_client is None:
        _default_client = LLMClient()
    return _default_client

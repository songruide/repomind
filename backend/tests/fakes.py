"""测试用的确定性 Embedding：按词元哈希到固定维度，同词越多相似度越高。"""

from __future__ import annotations

import zlib

import numpy as np

from app.store.fts import tokenize


class FakeEmbedder:
    configured = True

    def __init__(self, dim: int = 64) -> None:
        self.dim = dim

    def _vec(self, text: str) -> list[float]:
        vec = np.zeros(self.dim, dtype=np.float32)
        for tok in tokenize(text):
            vec[zlib.crc32(tok.encode("utf-8")) % self.dim] += 1.0
        norm = float(np.linalg.norm(vec))
        return (vec / norm).tolist() if norm > 0 else vec.tolist()

    def embed(self, texts: list[str]) -> list[list[float]]:
        return [self._vec(t) for t in texts]

    def embed_query(self, text: str) -> list[float]:
        return self._vec(text)


class FakeLLM:
    """按脚本返回固定内容的 LLM 客户端；脚本用完后重复最后一条。"""

    configured = True

    def __init__(self, responses: list[str]) -> None:
        self.responses = list(responses)
        self.calls = 0
        self.messages_log: list[list[dict]] = []

    def chat(self, messages: list[dict], **kwargs) -> "LLMResponse":
        from app.core.llm import LLMResponse

        self.messages_log.append(messages)
        content = self.responses[min(self.calls, len(self.responses) - 1)]
        self.calls += 1
        return LLMResponse(
            content=content,
            usage={"prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15},
            latency_ms=1.0,
        )

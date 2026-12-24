"""Embedding 客户端：OpenAI 兼容 /embeddings 接口（默认 DashScope text-embedding-v3）。

未配置 API Key 时 configured=False，检索层会自动降级为 BM25，不抛异常。
"""

from __future__ import annotations

import httpx

from app.core.config import settings


class EmbeddingError(RuntimeError):
    pass


class EmbeddingClient:
    def __init__(
        self,
        base_url: str | None = None,
        api_key: str | None = None,
        model: str | None = None,
        dim: int | None = None,
        timeout: float = 60.0,
    ) -> None:
        self.base_url = (base_url or settings.embedding_base_url).rstrip("/")
        self.api_key = settings.embedding_api_key if api_key is None else api_key
        self.model = model or settings.embedding_model
        self.dim = settings.embedding_dim if dim is None else dim
        self.timeout = timeout

    @property
    def configured(self) -> bool:
        return bool(self.api_key)

    def embed(self, texts: list[str]) -> list[list[float]]:
        if not self.configured:
            raise EmbeddingError("未配置 EMBEDDING_API_KEY，无法生成向量")
        if not texts:
            return []
        batch_size = max(1, settings.embedding_batch_size)
        out: list[list[float]] = []
        for i in range(0, len(texts), batch_size):
            batch = texts[i : i + batch_size]
            payload: dict = {"model": self.model, "input": batch}
            if self.dim:
                payload["dimensions"] = self.dim
            try:
                resp = httpx.post(
                    f"{self.base_url}/embeddings",
                    json=payload,
                    headers={"Authorization": f"Bearer {self.api_key}"},
                    timeout=self.timeout,
                )
                resp.raise_for_status()
                data = resp.json()["data"]
            except httpx.HTTPStatusError as e:  # pragma: no cover - 网络分支
                raise EmbeddingError(f"Embedding 接口返回 {e.response.status_code}") from e
            except Exception as e:  # pragma: no cover - 网络分支
                raise EmbeddingError(f"Embedding 请求失败：{e}") from e
            data.sort(key=lambda d: d.get("index", 0))
            out.extend(d["embedding"] for d in data)
        return out

    def embed_query(self, text: str) -> list[float]:
        return self.embed([text])[0]


_default_client: EmbeddingClient | None = None


def get_embedding_client() -> EmbeddingClient:
    global _default_client
    if _default_client is None:
        _default_client = EmbeddingClient()
    return _default_client

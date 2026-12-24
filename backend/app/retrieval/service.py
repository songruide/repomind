"""统一检索入口：bm25 / vector / hybrid（RRF 融合），向量不可用时自动降级为 BM25。"""

from __future__ import annotations

from dataclasses import dataclass, field, replace

from sqlalchemy.orm import Session

from app.core.embeddings import EmbeddingClient, get_embedding_client
from app.retrieval.bm25 import search_bm25
from app.retrieval.hits import Hit
from app.retrieval.rrf import rrf_fuse
from app.retrieval.vector import search_vector

STRATEGIES = ("bm25", "vector", "hybrid")


def _with_rank(hits: list[Hit], field_name: str) -> list[Hit]:
    return [replace(h, **{field_name: i}) for i, h in enumerate(hits, start=1)]


@dataclass
class SearchOutcome:
    strategy: str
    results: list[Hit] = field(default_factory=list)
    degraded: bool = False
    message: str = ""


def search_chunks(
    db: Session,
    repo_id: int,
    query: str,
    k: int = 8,
    strategy: str = "hybrid",
    path_glob: str | None = None,
    lang: str | None = None,
    kind: str | None = None,
    embedder: EmbeddingClient | None = None,
) -> SearchOutcome:
    if strategy not in STRATEGIES:
        raise ValueError(f"strategy 只能是 {STRATEGIES} 之一")
    pool = max(k * 3, 20)

    bm25_hits: list[Hit] = []
    vector_hits: list[Hit] = []
    degraded = False
    message = ""

    if strategy in ("bm25", "hybrid"):
        bm25_hits = search_bm25(db, repo_id, query, k=pool, path_glob=path_glob, lang=lang, kind=kind)

    if strategy in ("vector", "hybrid"):
        client = embedder or get_embedding_client()
        if client is None or not client.configured:
            degraded = True
            message = "未配置 EMBEDDING_API_KEY，向量检索不可用，已降级为 BM25"
        else:
            try:
                query_vec = client.embed_query(query)
                vector_hits = search_vector(
                    db, repo_id, query_vec, k=pool, path_glob=path_glob, lang=lang, kind=kind
                )
                if not vector_hits:
                    message = "该仓库没有向量索引（索引时未配置 Embedding Key），已降级为 BM25" if strategy == "hybrid" else "该仓库没有向量索引"
            except Exception as e:  # pragma: no cover - 网络分支
                degraded = True
                message = f"向量检索失败，已降级为 BM25：{e}"

    if strategy == "bm25":
        results = _with_rank(bm25_hits[:k], "bm25_rank")
    elif strategy == "vector":
        results = _with_rank(vector_hits[:k], "vector_rank")
    else:
        if vector_hits:
            results = rrf_fuse([bm25_hits, vector_hits], k=60, top_n=k)
        else:
            degraded = degraded or bool(bm25_hits)
            results = _with_rank(bm25_hits[:k], "bm25_rank")

    return SearchOutcome(strategy=strategy, results=results, degraded=degraded, message=message)

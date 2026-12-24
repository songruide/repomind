"""RRF（Reciprocal Rank Fusion）融合多路检索结果。"""

from __future__ import annotations

from dataclasses import replace

from app.retrieval.hits import Hit


def rrf_fuse(ranked_lists: list[list[Hit]], k: int = 60, top_n: int = 8) -> list[Hit]:
    """score = Σ 1 / (k + rank)，rank 从 1 开始；同名 chunk 只保留一条并记录各路名次。"""
    fused: dict[int, float] = {}
    best: dict[int, Hit] = {}
    bm25_rank: dict[int, int] = {}
    vector_rank: dict[int, int] = {}

    for list_idx, hits in enumerate(ranked_lists):
        for rank, hit in enumerate(hits, start=1):
            fused[hit.chunk_id] = fused.get(hit.chunk_id, 0.0) + 1.0 / (k + rank)
            if hit.chunk_id not in best:
                best[hit.chunk_id] = hit
            if list_idx == 0:
                bm25_rank[hit.chunk_id] = rank
            else:
                vector_rank[hit.chunk_id] = rank

    ordered = sorted(fused.items(), key=lambda kv: (-kv[1], kv[0]))[:top_n]
    out: list[Hit] = []
    for cid, score in ordered:
        hit = best[cid]
        out.append(
            replace(
                hit,
                score=score,
                bm25_rank=bm25_rank.get(cid),
                vector_rank=vector_rank.get(cid),
            )
        )
    return out

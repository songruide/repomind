from app.retrieval.hits import Hit
from app.retrieval.rrf import rrf_fuse


def _hit(cid: int) -> Hit:
    return Hit(
        chunk_id=cid,
        path=f"f{cid}.py",
        start_line=1,
        end_line=2,
        kind="symbol",
        qualname=f"fn{cid}",
        text="x",
        score=0.0,
    )


def test_rrf_merges_and_ranks() -> None:
    bm25 = [_hit(1), _hit(2), _hit(3)]
    vector = [_hit(3), _hit(2), _hit(4)]
    fused = rrf_fuse([bm25, vector], k=60, top_n=3)
    # 2 和 3 同时出现在两路，应该排在最前；1 只在一路第 1
    scores = {h.chunk_id: h.score for h in fused}
    assert scores[2] == 1 / 62 + 1 / 62
    assert scores[3] == 1 / 63 + 1 / 61
    assert fused[0].chunk_id == 3  # 63+61 略优于 62+62
    assert fused[0].bm25_rank == 3 and fused[0].vector_rank == 1
    assert len(fused) == 3
    assert fused[-1].chunk_id == 1
    assert fused[-1].bm25_rank == 1 and fused[-1].vector_rank is None


def test_rrf_handles_empty_lists() -> None:
    assert rrf_fuse([[], []]) == []
    only = rrf_fuse([[_hit(5)], []], top_n=5)
    assert len(only) == 1 and only[0].chunk_id == 5 and only[0].vector_rank is None

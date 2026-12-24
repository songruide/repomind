"""向量存取与内存内余弦检索。

向量以 float32 小端字节串存 chunk_vecs.vec；查询时按仓库加载成矩阵并做 L2 归一化，
进程内按 (chunk 数, 维度和) 做简单缓存，重新索引后自动失效。
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np
from sqlalchemy import text
from sqlalchemy.orm import Session


@dataclass
class VectorIndex:
    key: tuple[int, int]
    ids: np.ndarray  # int64 (n,)
    matrix: np.ndarray  # float32 (n, dim)，行已归一化
    meta: dict[int, tuple[str, int, int, str, str | None]]  # chunk_id -> (path, start, end, kind, qualname)


_CACHE: dict[int, VectorIndex] = {}


def clear_cache(repo_id: int | None = None) -> None:
    if repo_id is None:
        _CACHE.clear()
    else:
        _CACHE.pop(repo_id, None)


def save_vectors(db: Session, items: list[tuple[int, list[float]]]) -> int:
    if not items:
        return 0
    payload = []
    for chunk_id, vec in items:
        arr = np.asarray(vec, dtype=np.float32)
        payload.append({"cid": chunk_id, "dim": int(arr.shape[0]), "vec": arr.tobytes()})
    db.execute(
        text("INSERT INTO chunk_vecs(chunk_id, dim, vec) VALUES (:cid, :dim, :vec)"),
        payload,
    )
    return len(payload)


def load_index(db: Session, repo_id: int) -> VectorIndex:
    key_row = db.execute(
        text(
            "SELECT COUNT(*), COALESCE(SUM(v.dim), 0) FROM chunk_vecs v "
            "JOIN chunks c ON c.id = v.chunk_id WHERE c.repo_id = :rid"
        ),
        {"rid": repo_id},
    ).one()
    key = (int(key_row[0]), int(key_row[1]))
    cached = _CACHE.get(repo_id)
    if cached is not None and cached.key == key:
        return cached

    rows = db.execute(
        text(
            "SELECT v.chunk_id, v.dim, v.vec, c.path, c.start_line, c.end_line, c.kind, s.qualname "
            "FROM chunk_vecs v JOIN chunks c ON c.id = v.chunk_id "
            "LEFT JOIN symbols s ON s.id = c.symbol_id WHERE c.repo_id = :rid"
        ),
        {"rid": repo_id},
    ).all()

    ids: list[int] = []
    vecs: list[np.ndarray] = []
    meta: dict[int, tuple[str, int, int, str, str | None]] = {}
    dim: int | None = None
    for cid, d, blob, path, start, end, kind, qualname in rows:
        if dim is None:
            dim = int(d)
        if int(d) != dim or len(blob) != dim * 4:
            continue
        ids.append(int(cid))
        vecs.append(np.frombuffer(blob, dtype=np.float32).copy())
        meta[int(cid)] = (path, int(start), int(end), kind, qualname)

    if not ids:
        index = VectorIndex(key=key, ids=np.zeros(0, dtype=np.int64), matrix=np.zeros((0, 0), dtype=np.float32), meta={})
    else:
        matrix = np.vstack(vecs).astype(np.float32)
        norms = np.linalg.norm(matrix, axis=1, keepdims=True)
        norms[norms == 0] = 1.0
        matrix = matrix / norms
        index = VectorIndex(key=key, ids=np.asarray(ids, dtype=np.int64), matrix=matrix, meta=meta)
    _CACHE[repo_id] = index
    return index


def search_vector(
    db: Session,
    repo_id: int,
    query_vec: list[float] | np.ndarray,
    k: int = 8,
    path_glob: str | None = None,
    lang: str | None = None,
    kind: str | None = None,
) -> list[tuple[int, float]]:
    """返回 [(chunk_id, cosine)]，按相似度降序。"""
    index = load_index(db, repo_id)
    if len(index.ids) == 0:
        return []
    q = np.asarray(query_vec, dtype=np.float32)
    norm = float(np.linalg.norm(q))
    if norm == 0 or q.shape[0] != index.matrix.shape[1]:
        return []
    q = q / norm
    sims = index.matrix @ q

    if path_glob is not None or lang is not None or kind is not None:
        import fnmatch

        lang_by_path = _lang_map(db, repo_id) if lang is not None else {}
        mask = np.zeros(len(index.ids), dtype=bool)
        for i, cid in enumerate(index.ids.tolist()):
            path, _s, _e, ckind, _q = index.meta[cid]
            if path_glob is not None and not fnmatch.fnmatchcase(path, path_glob):
                continue
            if lang is not None and lang_by_path.get(path) != lang:
                continue
            if kind is not None and ckind != kind:
                continue
            mask[i] = True
        if not mask.any():
            return []
        sims = np.where(mask, sims, -np.inf)

    order = np.argsort(-sims)[:k]
    return [(int(index.ids[i]), float(sims[i])) for i in order if np.isfinite(sims[i])]


def _lang_map(db: Session, repo_id: int) -> dict[str, str]:
    rows = db.execute(text("SELECT path, lang FROM files WHERE repo_id = :rid"), {"rid": repo_id}).all()
    return {r[0]: r[1] for r in rows}

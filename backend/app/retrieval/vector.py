"""向量检索：加载仓库向量索引并做余弦 TopK。"""

from __future__ import annotations

from sqlalchemy import text
from sqlalchemy.orm import Session

from app.retrieval.hits import Hit
from app.store import vectors as vector_store


def search_vector(
    db: Session,
    repo_id: int,
    query_vec: list[float],
    k: int = 8,
    path_glob: str | None = None,
    lang: str | None = None,
    kind: str | None = None,
) -> list[Hit]:
    scored = vector_store.search_vector(
        db, repo_id, query_vec, k=k, path_glob=path_glob, lang=lang, kind=kind
    )
    if not scored:
        return []
    index = vector_store.load_index(db, repo_id)
    ids = [cid for cid, _ in scored]
    placeholders = ", ".join(f":id{i}" for i in range(len(ids)))
    rows = db.execute(
        text(
            f"SELECT id, path, start_line, end_line, kind, text, symbol_id FROM chunks WHERE id IN ({placeholders})"
        ),
        {f"id{i}": cid for i, cid in enumerate(ids)},
    ).all()
    by_id = {int(r[0]): r for r in rows}
    hits: list[Hit] = []
    for cid, score in scored:
        row = by_id.get(cid)
        if row is None:
            continue
        _path, _s, _e, _kind, qualname = index.meta[cid]
        hits.append(
            Hit(
                chunk_id=cid,
                path=row[1],
                start_line=int(row[2]),
                end_line=int(row[3]),
                kind=row[4],
                qualname=qualname,
                text=row[5],
                score=score,
            )
        )
    return hits

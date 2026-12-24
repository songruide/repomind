"""BM25 检索：FTS5 + bm25() 排序，支持路径 glob / 语言 / chunk 类型过滤。"""

from __future__ import annotations

from sqlalchemy import text
from sqlalchemy.orm import Session

from app.retrieval.hits import Hit
from app.store.fts import build_match_query

_SQL = """
SELECT c.id, c.path, c.start_line, c.end_line, c.kind, c.text, s.qualname, bm25(chunks_fts) AS rank_score
FROM chunks_fts
JOIN chunks c ON c.id = chunks_fts.chunk_id
JOIN files f ON f.id = c.file_id
LEFT JOIN symbols s ON s.id = c.symbol_id
WHERE chunks_fts MATCH :match
  AND c.repo_id = :repo_id
  AND (:lang IS NULL OR f.lang = :lang)
  AND (:path_glob IS NULL OR c.path GLOB :path_glob)
  AND (:kind IS NULL OR c.kind = :kind)
ORDER BY rank_score
LIMIT :k
"""


def search_bm25(
    db: Session,
    repo_id: int,
    query: str,
    k: int = 8,
    path_glob: str | None = None,
    lang: str | None = None,
    kind: str | None = None,
) -> list[Hit]:
    match = build_match_query(query)
    if not match:
        return []
    rows = db.execute(
        text(_SQL),
        {
            "match": match,
            "repo_id": repo_id,
            "lang": lang,
            "path_glob": path_glob,
            "kind": kind,
            "k": k,
        },
    ).all()
    hits: list[Hit] = []
    for cid, path, start, end, ckind, body, qualname, rank_score in rows:
        hits.append(
            Hit(
                chunk_id=int(cid),
                path=path,
                start_line=int(start),
                end_line=int(end),
                kind=ckind,
                qualname=qualname,
                text=body,
                score=-float(rank_score),  # bm25 返回负值，越小越相关
            )
        )
    return hits

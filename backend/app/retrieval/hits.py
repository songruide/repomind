"""检索结果的数据结构。"""

from __future__ import annotations

from dataclasses import asdict, dataclass


@dataclass
class Hit:
    chunk_id: int
    path: str
    start_line: int
    end_line: int
    kind: str
    qualname: str | None
    text: str
    score: float
    bm25_rank: int | None = None
    vector_rank: int | None = None

    def to_dict(self, snippet_chars: int = 400) -> dict:
        d = asdict(self)
        text = d.pop("text")
        d["snippet"] = text if len(text) <= snippet_chars else text[:snippet_chars] + "…"
        return d

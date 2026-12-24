"""FTS5 预分词与写入/删除。

索引侧：中文按单字切 token，英文标识符拆 snake_case / camelCase 子词，同时保留原词；
查询侧：中文按二元短语（"用 户" 这种相邻两字短语）匹配，英文按拆词后的词元 OR 匹配。
这样 unicode61 分词器也能同时兼顾中文注释与代码标识符。
"""

from __future__ import annotations

import re

from sqlalchemy import text
from sqlalchemy.orm import Session

_CJK_RE = re.compile(r"[\u4e00-\u9fff]")
_WORD_RE = re.compile(r"[A-Za-z_][A-Za-z0-9_]*|[0-9]+")
_CAMEL_RE = re.compile(r"[A-Z]+(?=[A-Z][a-z])|[A-Z]?[a-z]+|[A-Z]+|[0-9]+")


def tokenize(text: str) -> list[str]:
    tokens: list[str] = []
    i = 0
    n = len(text)
    while i < n:
        ch = text[i]
        if "\u4e00" <= ch <= "\u9fff":
            tokens.append(ch)
            i += 1
            continue
        m = _WORD_RE.match(text, i)
        if m is None:
            i += 1
            continue
        word = m.group(0)
        low = word.lower()
        tokens.append(low)
        parts = [p for p in word.split("_") if p] if "_" in word else [word]
        if "_" in word:
            for p in parts:
                if p.lower() != low:
                    tokens.append(p.lower())
        for p in parts:
            sub = _CAMEL_RE.findall(p)
            if len(sub) > 1:
                for s in sub:
                    sl = s.lower()
                    if sl != low:
                        tokens.append(sl)
        i = m.end()
    return tokens


def fts_body(text: str) -> str:
    return " ".join(tokenize(text))


def _quote(token: str) -> str:
    return '"' + token.replace('"', '""') + '"'


def build_match_query(query: str) -> str:
    """把自然语言查询转成 FTS5 MATCH 表达式（词元之间 OR）。"""
    terms: list[str] = []
    i = 0
    n = len(query)
    while i < n:
        ch = query[i]
        if "\u4e00" <= ch <= "\u9fff":
            j = i
            while j < n and "\u4e00" <= query[j] <= "\u9fff":
                j += 1
            run = query[i:j]
            if len(run) == 1:
                terms.append(_quote(run))
            else:
                for k in range(len(run) - 1):
                    terms.append(_quote(f"{run[k]} {run[k + 1]}"))
            i = j
            continue
        m = _WORD_RE.match(query, i)
        if m is not None:
            for tok in tokenize(m.group(0)):
                terms.append(_quote(tok))
            i = m.end()
            continue
        i += 1

    seen: set[str] = set()
    uniq: list[str] = []
    for t in terms:
        if t not in seen:
            seen.add(t)
            uniq.append(t)
    return " OR ".join(uniq)


def insert_fts_rows(db: Session, rows: list[tuple[int, str, str, str]]) -> None:
    """rows: (chunk_id, path, lang, body_tokenized)；rowid 与 chunk_id 对齐，便于按 id 删除。"""
    if not rows:
        return
    db.execute(
        text(
            "INSERT INTO chunks_fts(rowid, chunk_id, path, lang, body) "
            "VALUES (:rid, :cid, :path, :lang, :body)"
        ),
        [
            {"rid": cid, "cid": cid, "path": path, "lang": lang, "body": body}
            for cid, path, lang, body in rows
        ],
    )


def delete_fts_by_chunk_ids(db: Session, chunk_ids: list[int]) -> None:
    if not chunk_ids:
        return
    db.execute(
        text("DELETE FROM chunks_fts WHERE rowid = :rid"),
        [{"rid": cid} for cid in chunk_ids],
    )


def delete_fts_for_repo(db: Session, repo_id: int) -> None:
    ids = [r[0] for r in db.execute(text("SELECT id FROM chunks WHERE repo_id = :rid"), {"rid": repo_id}).all()]
    delete_fts_by_chunk_ids(db, ids)

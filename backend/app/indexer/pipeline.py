"""索引管线：遍历 → 解析 → 切片 → 建 import 边 → 写 FTS 与向量。"""

from __future__ import annotations

import hashlib
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable

from sqlalchemy import text
from sqlalchemy.orm import Session

from app.core.embeddings import EmbeddingClient, get_embedding_client
from app.db.models import Chunk, Edge, File, Repo, Symbol
from app.indexer.chunker import build_chunks
from app.indexer.parser import ImportDraft, parse_file
from app.indexer.walker import iter_files
from app.store import fts as fts_store
from app.store import vectors as vector_store

ProgressFn = Callable[[dict], None]


def _clear_repo_data(db: Session, repo_id: int) -> None:
    fts_store.delete_fts_for_repo(db, repo_id)
    params = {"rid": repo_id}
    db.execute(
        text("DELETE FROM chunk_vecs WHERE chunk_id IN (SELECT id FROM chunks WHERE repo_id = :rid)"), params
    )
    db.execute(text("DELETE FROM edges WHERE repo_id = :rid"), params)
    db.execute(text("DELETE FROM chunks WHERE repo_id = :rid"), params)
    db.execute(text("DELETE FROM symbols WHERE repo_id = :rid"), params)
    db.execute(text("DELETE FROM files WHERE repo_id = :rid"), params)
    vector_store.clear_cache(repo_id)


def _resolve_python_import(imp: ImportDraft, current_path: str, paths: set[str]) -> set[str]:
    out: set[str] = set()

    def add(candidates: list[str]) -> None:
        for c in candidates:
            if c in paths:
                out.add(c)

    if imp.level == 0:
        if not imp.module:
            return out
        mod_path = imp.module.replace(".", "/")
        add([f"{mod_path}.py", f"{mod_path}/__init__.py"])
        if not out:
            # src 布局或包目录不在仓库根：按后缀匹配一次
            suffixes = (f"{mod_path}.py", f"{mod_path}/__init__.py")
            for p in paths:
                if p.endswith("/" + suffixes[0]) or p.endswith("/" + suffixes[1]):
                    out.add(p)
                    break
        return out

    cur_dir = current_path.rsplit("/", 1)[0] if "/" in current_path else ""
    base = cur_dir.split("/") if cur_dir else []
    up = imp.level - 1
    if up > len(base):
        return out
    if up:
        base = base[: len(base) - up]
    if imp.module:
        parts = base + imp.module.split("/")
        add(["/".join(parts) + ".py", "/".join(parts) + "/__init__.py"])
    else:
        for name in imp.names:
            parts = base + [name]
            add(["/".join(parts) + ".py", "/".join(parts) + "/__init__.py"])
    return out


_JS_EXTS = ("", ".ts", ".tsx", ".js", ".jsx", ".mjs", ".cjs", ".mts", ".vue")


def _resolve_js_import(module: str, current_path: str, paths: set[str]) -> str | None:
    if not (module.startswith(".") or module.startswith("/")):
        return None
    cur_dir = current_path.rsplit("/", 1)[0] if "/" in current_path else ""
    parts = cur_dir.split("/") if cur_dir else []
    for seg in module.split("/"):
        if seg in ("", "."):
            continue
        if seg == "..":
            if parts:
                parts.pop()
        else:
            parts.append(seg)
    base = "/".join(parts)
    candidates = [base + e for e in _JS_EXTS] + [
        base + "/index" + e for e in (".ts", ".tsx", ".js", ".jsx")
    ]
    for c in candidates:
        if c in paths:
            return c
    return None


def _index_impl(
    db: Session,
    repo: Repo,
    source_path: Path,
    embedder: EmbeddingClient | None,
    progress: ProgressFn | None,
) -> dict:
    started = time.perf_counter()
    repo_id = repo.id

    _clear_repo_data(db, repo_id)
    repo.status = "indexing"
    repo.stats_json = {"phase": "walking"}
    db.commit()

    files = iter_files(source_path)
    total = len(files)
    stats: dict = {
        "files_total": total,
        "files_indexed": 0,
        "files_skipped": 0,
        "symbols": 0,
        "chunks": 0,
        "imports": 0,
        "import_edges": 0,
        "embeddings": 0,
        "parse_failures": 0,
        "languages": {},
    }

    path_to_file_id: dict[str, int] = {}
    import_drafts: list[tuple[int, str, ImportDraft]] = []
    fts_rows: list[tuple[int, str, str, str]] = []
    embed_texts: list[tuple[int, str]] = []

    for idx, sf in enumerate(files):
        try:
            raw = sf.abs_path.read_bytes()
        except OSError:  # pragma: no cover
            stats["files_skipped"] += 1
            continue
        if b"\x00" in raw[:4096]:
            stats["files_skipped"] += 1
            continue

        content = raw.decode("utf-8", errors="replace")
        lines = content.splitlines()
        sha = hashlib.sha256(raw).hexdigest()
        frow = File(repo_id=repo_id, path=sf.path, lang=sf.lang, loc=len(lines), sha256=sha)
        db.add(frow)
        db.flush()
        path_to_file_id[sf.path] = frow.id

        parsed = parse_file(sf.path, sf.lang, content)
        if not parsed.parse_ok:
            stats["parse_failures"] += 1

        qual_to_id: dict[str, int] = {}
        sym_rows: list[Symbol] = []
        for sd in parsed.symbols:
            srow = Symbol(
                repo_id=repo_id,
                file_id=frow.id,
                parent_id=qual_to_id.get(sd.parent_qualname) if sd.parent_qualname else None,
                kind=sd.kind,
                name=sd.name,
                qualname=sd.qualname,
                start_line=sd.start_line,
                end_line=sd.end_line,
                signature=sd.signature,
                docstring=sd.docstring,
            )
            db.add(srow)
            db.flush()
            qual_to_id[sd.qualname] = srow.id
            sym_rows.append(srow)

        for cd in build_chunks(sf.path, sf.lang, content, parsed):
            symbol_id = None
            if cd.symbol_index is not None and 0 <= cd.symbol_index < len(sym_rows):
                symbol_id = sym_rows[cd.symbol_index].id
            crow = Chunk(
                repo_id=repo_id,
                file_id=frow.id,
                symbol_id=symbol_id,
                kind=cd.kind,
                path=cd.path,
                start_line=cd.start_line,
                end_line=cd.end_line,
                text=cd.text,
                token_count=max(1, len(cd.text) // 3),
            )
            db.add(crow)
            db.flush()
            fts_source = f"{cd.path} {cd.qualname or ''} {cd.text}"
            fts_rows.append((crow.id, cd.path, sf.lang, fts_store.fts_body(fts_source)))
            embed_texts.append((crow.id, f"{cd.path}\n{cd.qualname or ''}\n{cd.text}"[:2000]))
            stats["chunks"] += 1

        for imp in parsed.imports:
            import_drafts.append((frow.id, sf.path, imp))

        stats["symbols"] += len(parsed.symbols)
        stats["imports"] += len(parsed.imports)
        stats["files_indexed"] += 1
        stats["languages"][sf.lang] = stats["languages"].get(sf.lang, 0) + 1

        if progress and (idx % 20 == 0 or idx == total - 1):
            repo.stats_json = {**stats, "phase": "indexing", "files_done": idx + 1}
            db.commit()
            progress({"phase": "indexing", "files_done": idx + 1, "files_total": total})

    # import 边解析（所有文件都入库后再解析目标）
    all_paths = set(path_to_file_id)
    edges_seen: set[tuple[int, int]] = set()
    for file_id, path, imp in import_drafts:
        if path.endswith(".py"):
            targets = _resolve_python_import(imp, path, all_paths)
        else:
            tgt = _resolve_js_import(imp.module, path, all_paths)
            targets = {tgt} if tgt else set()
        for tgt_path in targets:
            dst_id = path_to_file_id[tgt_path]
            if dst_id == file_id or (file_id, dst_id) in edges_seen:
                continue
            edges_seen.add((file_id, dst_id))
            db.add(
                Edge(
                    repo_id=repo_id,
                    kind="import",
                    src_file_id=file_id,
                    dst_file_id=dst_id,
                    line=imp.line,
                )
            )
    stats["import_edges"] = len(edges_seen)

    fts_store.insert_fts_rows(db, fts_rows)

    client = embedder if embedder is not None else get_embedding_client()
    if client is not None and getattr(client, "configured", False) and embed_texts:
        try:
            vectors = client.embed([t for _, t in embed_texts])
            if len(vectors) == len(embed_texts):
                vector_store.save_vectors(db, [(cid, v) for (cid, _), v in zip(embed_texts, vectors)])
                stats["embeddings"] = len(vectors)
            else:
                stats["embedding_error"] = "返回向量数量与输入不一致"
        except Exception as e:  # 向量失败不影响 BM25 可用
            stats["embedding_error"] = str(e)[:200]

    stats["elapsed_ms"] = round((time.perf_counter() - started) * 1000, 1)
    repo.status = "ready"
    repo.stats_json = stats
    repo.indexed_at = datetime.now(timezone.utc).replace(tzinfo=None)
    db.commit()
    return stats


def index_repo(
    db: Session,
    repo: Repo,
    source_path: Path,
    embedder: EmbeddingClient | None = None,
    progress: ProgressFn | None = None,
) -> dict:
    repo_id = repo.id
    try:
        return _index_impl(db, repo, Path(source_path), embedder, progress)
    except Exception as e:
        db.rollback()
        failed = db.get(Repo, repo_id)
        if failed is not None:
            failed.status = "failed"
            failed.stats_json = {"phase": "failed", "error": str(e)[:500]}
            db.commit()
        raise

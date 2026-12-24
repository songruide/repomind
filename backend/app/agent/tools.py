"""Agent 的 6 个只读工具：search_code / read_file / grep / references / tree / answer。

除 answer 外全部只读；每个工具返回给模型看的文本 + 可被引用校验器核验的 Evidence 列表。
"""

from __future__ import annotations

import fnmatch
import re
from dataclasses import dataclass, field
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.agent.evidence import Evidence
from app.core.embeddings import EmbeddingClient, get_embedding_client
from app.db.models import File, Repo, Symbol
from app.indexer.source import local_repo_path
from app.indexer.walker import iter_files
from app.retrieval.service import search_chunks

MAX_READ_LINES = 200
MAX_EVIDENCE_TEXT = 1500


@dataclass
class ToolResult:
    content: str
    evidence: list[Evidence] = field(default_factory=list)
    ok: bool = True


def _safe_join(root: Path, rel: str) -> Path | None:
    rel = rel.replace("\\", "/").lstrip("/")
    candidate = (root / rel).resolve()
    try:
        candidate.relative_to(root.resolve())
    except ValueError:
        return None
    return candidate


def _clean_rel(path: str) -> str:
    p = path.replace("\\", "/").strip()
    while p.startswith("./"):
        p = p[2:]
    return p.lstrip("/")


# --------------------------------------------------------------------------- search_code
def tool_search_code(
    db: Session,
    repo: Repo,
    args: dict,
    embedder: EmbeddingClient | None = None,
) -> ToolResult:
    query = str(args.get("query") or "").strip()
    if not query:
        return ToolResult("错误：query 不能为空", ok=False)
    try:
        k = max(1, min(int(args.get("k") or 8), 12))
    except (TypeError, ValueError):
        k = 8
    lang = args.get("lang") or None
    path_glob = args.get("path_glob") or None
    outcome = search_chunks(
        db,
        repo.id,
        query,
        k=k,
        strategy="hybrid",
        path_glob=path_glob,
        lang=lang,
        embedder=embedder or get_embedding_client(),
    )
    if not outcome.results:
        return ToolResult("没有检索到相关片段，请换关键词，或尝试 grep / tree。")
    blocks: list[str] = []
    evidence: list[Evidence] = []
    for i, h in enumerate(outcome.results, start=1):
        label = f"{h.kind}, {h.qualname}" if h.qualname else h.kind
        blocks.append(f"[{i}] {h.path}:{h.start_line}-{h.end_line} ({label})\n{h.text[:900]}")
        evidence.append(
            Evidence(
                path=h.path,
                start_line=h.start_line,
                end_line=h.end_line,
                text=h.text[:MAX_EVIDENCE_TEXT],
                source="search_code",
            )
        )
    note = f"\n\n（检索提示：{outcome.message}）" if outcome.message else ""
    return ToolResult("\n\n".join(blocks) + note, evidence=evidence)


# --------------------------------------------------------------------------- read_file
def tool_read_file(repo: Repo, args: dict) -> ToolResult:
    rel = _clean_rel(str(args.get("path") or ""))
    if not rel:
        return ToolResult("错误：path 不能为空", ok=False)
    try:
        start = int(args.get("start_line") or 1)
        end = int(args.get("end_line") or (start + 79))
    except (TypeError, ValueError):
        return ToolResult("错误：start_line / end_line 必须是整数", ok=False)
    if start < 1:
        start = 1
    if end < start:
        end = start
    root = local_repo_path(repo)
    target = _safe_join(root, rel)
    if target is None or not target.is_file():
        return ToolResult(f"错误：文件不存在：{rel}", ok=False)
    try:
        lines = target.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError as e:  # pragma: no cover
        return ToolResult(f"错误：读取失败：{e}", ok=False)
    total = len(lines)
    if start > total:
        return ToolResult(f"错误：start_line={start} 超出文件总行数 {total}", ok=False)
    end = min(end, total, start + MAX_READ_LINES - 1)
    numbered = "\n".join(f"{ln}: {lines[ln - 1]}" for ln in range(start, end + 1))
    content = f"文件 {rel} 第 {start}-{end} 行（共 {total} 行）：\n{numbered}"
    text = "\n".join(lines[start - 1 : end])
    return ToolResult(
        content,
        evidence=[Evidence(rel, start, end, text[:MAX_EVIDENCE_TEXT], "read_file")],
    )


# --------------------------------------------------------------------------- grep
def tool_grep(repo: Repo, args: dict) -> ToolResult:
    pattern = str(args.get("pattern") or "")
    if not pattern:
        return ToolResult("错误：pattern 不能为空", ok=False)
    try:
        rx = re.compile(pattern)
    except re.error as e:
        return ToolResult(f"错误：正则无效：{e}", ok=False)
    glob = args.get("glob") or None
    try:
        max_results = max(1, min(int(args.get("max_results") or 30), 50))
    except (TypeError, ValueError):
        max_results = 30
    root = local_repo_path(repo)
    hits: list[str] = []
    evidence: list[Evidence] = []
    for sf in iter_files(root):
        if glob and not (
            fnmatch.fnmatchcase(sf.path, glob) or fnmatch.fnmatchcase(sf.path.rsplit("/", 1)[-1], glob)
        ):
            continue
        try:
            lines = sf.abs_path.read_text(encoding="utf-8", errors="replace").splitlines()
        except OSError:  # pragma: no cover
            continue
        for ln, line in enumerate(lines, start=1):
            if rx.search(line):
                hits.append(f"{sf.path}:{ln}: {line.strip()[:180]}")
                evidence.append(Evidence(sf.path, ln, ln, line[:MAX_EVIDENCE_TEXT], "grep"))
                if len(hits) >= max_results:
                    break
        if len(hits) >= max_results:
            break
    if not hits:
        return ToolResult(f"没有匹配到 /{pattern}/ 的内容。")
    tail = f"\n（结果已截断到 {max_results} 条）" if len(hits) >= max_results else ""
    return ToolResult("\n".join(hits) + tail, evidence=evidence)


# --------------------------------------------------------------------------- references
def tool_references(db: Session, repo: Repo, args: dict) -> ToolResult:
    raw_symbol = str(args.get("symbol") or "").strip()
    if not raw_symbol:
        return ToolResult("错误：symbol 不能为空", ok=False)
    symbol = raw_symbol.split(".")[-1]
    rows = db.execute(
        select(Symbol, File.path)
        .join(File, File.id == Symbol.file_id)
        .where(Symbol.repo_id == repo.id, Symbol.name == symbol)
    ).all()
    if not rows:
        rows = db.execute(
            select(Symbol, File.path)
            .join(File, File.id == Symbol.file_id)
            .where(Symbol.repo_id == repo.id, Symbol.qualname.like(f"%{symbol}%"))
        ).all()[:5]

    blocks: list[str] = []
    evidence: list[Evidence] = []
    def_lines: set[tuple[str, int]] = set()
    if rows:
        defs = []
        for sym, path in rows[:5]:
            defs.append(f"- {sym.kind} {sym.qualname} @ {path}:{sym.start_line}-{sym.end_line}")
            def_lines.add((path, sym.start_line))
        blocks.append("定义：\n" + "\n".join(defs))
        for sym, path in rows[:5]:
            evidence.append(
                Evidence(path, sym.start_line, sym.end_line, f"{sym.kind} {sym.qualname}", "references")
            )

    rx = re.compile(rf"\b{re.escape(symbol)}\b")
    root = local_repo_path(repo)
    refs: list[str] = []
    for sf in iter_files(root):
        try:
            lines = sf.abs_path.read_text(encoding="utf-8", errors="replace").splitlines()
        except OSError:  # pragma: no cover
            continue
        for ln, line in enumerate(lines, start=1):
            if rx.search(line):
                if (sf.path, ln) in def_lines:
                    continue
                refs.append(f"{sf.path}:{ln}: {line.strip()[:180]}")
                evidence.append(Evidence(sf.path, ln, ln, line[:MAX_EVIDENCE_TEXT], "references"))
                if len(refs) >= 30:
                    break
        if len(refs) >= 30:
            break

    if not blocks and not refs:
        return ToolResult(f"没有找到符号 {raw_symbol} 的定义或引用。")
    parts = []
    if blocks:
        parts.append(blocks[0])
    if refs:
        parts.append("引用位置：\n" + "\n".join(refs) + ("\n（已截断到 30 条）" if len(refs) >= 30 else ""))
    else:
        parts.append("没有找到其它引用位置。")
    return ToolResult("\n\n".join(parts), evidence=evidence)


# --------------------------------------------------------------------------- tree
def tool_tree(repo: Repo, args: dict) -> ToolResult:
    sub = _clean_rel(str(args.get("path") or ""))
    root = local_repo_path(repo)
    base = root / sub if sub else root
    if not base.is_dir():
        return ToolResult(f"错误：目录不存在：{sub}", ok=False)
    files = iter_files(base)
    grouped: dict[str, list[str]] = {}
    for sf in files:
        rel = sf.path if base == root else f"{sub}/{sf.path}"
        directory, _, name = rel.rpartition("/")
        grouped.setdefault(directory or ".", []).append(name)
    if not grouped:
        return ToolResult("（目录下没有可索引的文件）")
    lines = []
    for d in sorted(grouped)[:40]:
        names = sorted(grouped[d])
        more = f" …(+{len(names) - 12})" if len(names) > 12 else ""
        lines.append(f"{d}/: " + ", ".join(names[:12]) + more)
    if len(grouped) > 40:
        lines.append(f"…共 {len(grouped)} 个目录，已截断")
    return ToolResult("\n".join(lines))


# --------------------------------------------------------------------------- dispatcher
TOOL_NAMES = ("search_code", "read_file", "grep", "references", "tree", "answer")


def execute_tool(
    db: Session,
    repo: Repo,
    action: str,
    args: dict,
    embedder: EmbeddingClient | None = None,
) -> ToolResult:
    try:
        if action == "search_code":
            return tool_search_code(db, repo, args, embedder=embedder)
        if action == "read_file":
            return tool_read_file(repo, args)
        if action == "grep":
            return tool_grep(repo, args)
        if action == "references":
            return tool_references(db, repo, args)
        if action == "tree":
            return tool_tree(repo, args)
        return ToolResult(f"错误：未知工具 {action}，可用工具：{', '.join(TOOL_NAMES)}", ok=False)
    except Exception as e:  # 工具异常回传给模型，不中断循环
        return ToolResult(f"工具 {action} 执行失败：{e}", ok=False)

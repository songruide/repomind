"""切片：符号级 chunk（函数/方法/类头+文档串）、模块级窗口 chunk、Markdown 标题分节。"""

from __future__ import annotations

import re
from dataclasses import dataclass

from app.indexer.parser import ParsedFile, SymbolDraft

MAX_SYMBOL_LINES = 120
MAX_CLASS_LINES = 40
MAX_MODULE_LINES = 80
MAX_DOC_LINES = 100

_HEADING_RE = re.compile(r"^(#{1,6})\s+(.*)$")
_COMMENT_PREFIX = ("#", "//", "/*", "*", "-->", "<!--")
_IMPORT_PREFIX = ("import ", "from ", "using ", "require(")


@dataclass
class ChunkDraft:
    kind: str  # symbol / module / window / doc
    path: str
    start_line: int
    end_line: int
    text: str
    qualname: str | None = None
    symbol_index: int | None = None  # 对应 parsed.symbols 下标，便于回填 symbol_id


def _slice(lines: list[str], start: int, end: int) -> str:
    return "\n".join(lines[start - 1 : end])


def _is_meaningful(line: str) -> bool:
    s = line.strip()
    if not s:
        return False
    if s.startswith(_COMMENT_PREFIX):
        return False
    if s.startswith(_IMPORT_PREFIX):
        return False
    return True


def _class_end_line(sym: SymbolDraft, symbols: list[SymbolDraft]) -> int:
    """类 chunk 只取「类声明 → 第一个方法之前」的连续源码（含文档串与类属性）。"""
    end = sym.end_line
    for other in symbols:
        if other is sym:
            continue
        if other.parent_qualname == sym.qualname and other.kind == "method":
            if other.start_line > sym.start_line:
                end = min(end, other.start_line - 1)
            break
    return min(end, sym.start_line + MAX_CLASS_LINES - 1)


def _gap_chunks(lines: list[str], covered: list[tuple[int, int]], path: str) -> list[ChunkDraft]:
    total = len(lines)
    gaps: list[tuple[int, int]] = []
    cursor = 1
    for start, end in sorted(covered):
        if start > cursor:
            gaps.append((cursor, start - 1))
        cursor = max(cursor, end + 1)
    if cursor <= total:
        gaps.append((cursor, total))

    out: list[ChunkDraft] = []
    for g0, g1 in gaps:
        if sum(1 for ln in lines[g0 - 1 : g1] if _is_meaningful(ln)) < 2:
            continue
        w0 = g0
        while w0 <= g1:
            w1 = min(w0 + MAX_MODULE_LINES - 1, g1)
            text = _slice(lines, w0, w1)
            if text.strip():
                out.append(
                    ChunkDraft(
                        kind="module" if w0 == g0 and g0 == 1 else "window",
                        path=path,
                        start_line=w0,
                        end_line=w1,
                        text=text,
                    )
                )
            w0 = w1 + 1
    return out


def _code_chunks(path: str, lines: list[str], parsed: ParsedFile) -> list[ChunkDraft]:
    out: list[ChunkDraft] = []
    if not parsed.parse_ok and not parsed.symbols:
        # 解析失败：整文件按行窗口降级
        total = len(lines)
        for w0 in range(1, total + 1, MAX_MODULE_LINES):
            w1 = min(w0 + MAX_MODULE_LINES - 1, total)
            text = _slice(lines, w0, w1)
            if text.strip():
                out.append(ChunkDraft(kind="window", path=path, start_line=w0, end_line=w1, text=text))
        return out

    for idx, sym in enumerate(parsed.symbols):
        start = sym.start_line
        if sym.kind == "class":
            end = _class_end_line(sym, parsed.symbols)
        else:
            end = min(sym.end_line, sym.start_line + MAX_SYMBOL_LINES - 1)
        if end < start or start < 1 or start > len(lines):
            continue
        end = min(end, len(lines))
        text = _slice(lines, start, end)
        if not text.strip():
            continue
        out.append(
            ChunkDraft(
                kind="symbol",
                path=path,
                start_line=start,
                end_line=end,
                text=text,
                qualname=sym.qualname,
                symbol_index=idx,
            )
        )

    covered = [(s.start_line, min(s.end_line, len(lines))) for s in parsed.symbols]
    out.extend(_gap_chunks(lines, covered, path))
    return out


def _markdown_chunks(path: str, lines: list[str]) -> list[ChunkDraft]:
    total = len(lines)
    headings: list[tuple[int, str]] = []
    for i, line in enumerate(lines, start=1):
        m = _HEADING_RE.match(line)
        if m:
            headings.append((i, m.group(2).strip()))

    sections: list[tuple[int, int, str | None]] = []
    if not headings:
        sections.append((1, total, None))
    else:
        if headings[0][0] > 1:
            sections.append((1, headings[0][0] - 1, None))
        for k, (line_no, title) in enumerate(headings):
            end = headings[k + 1][0] - 1 if k + 1 < len(headings) else total
            sections.append((line_no, end, title))

    out: list[ChunkDraft] = []
    for s0, s1, title in sections:
        if s1 < s0:
            continue
        w0 = s0
        while w0 <= s1:
            w1 = min(w0 + MAX_DOC_LINES - 1, s1)
            text = _slice(lines, w0, w1)
            if text.strip():
                out.append(
                    ChunkDraft(
                        kind="doc",
                        path=path,
                        start_line=w0,
                        end_line=w1,
                        text=text,
                        qualname=title if w0 == s0 else None,
                    )
                )
            w0 = w1 + 1
    return out


def build_chunks(path: str, lang: str, source_text: str, parsed: ParsedFile) -> list[ChunkDraft]:
    lines = source_text.splitlines()
    if not lines:
        return []
    if lang == "markdown":
        return _markdown_chunks(path, lines)
    return _code_chunks(path, lines, parsed)

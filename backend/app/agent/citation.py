"""引用校验器：机械核验回答里的每条 [path:start-end]。

硬规则（任一不满足即 unverified）：
1. 文件在索引中；
2. 行号在文件范围内（1 <= start <= end <= loc）；
3. 引用区间与本次会话中工具实际返回过的 Evidence 有重叠（防止模型凭记忆编行号）。

软检查（只标注、不判失败）：回答里反引号标注的标识符是否出现在被引用的证据文本中。
"""

from __future__ import annotations

import re
from dataclasses import asdict, dataclass, field

from app.agent.evidence import Evidence

_INLINE_CITE_RE = re.compile(r"\[([A-Za-z0-9_./\\-]+\.[A-Za-z0-9]+):(\d+)(?:-(\d+))?\]")
_BACKTICK_RE = re.compile(r"`([^`]+)`")
_IDENT_RE = re.compile(r"[A-Za-z_][A-Za-z0-9_]{2,}")


@dataclass
class CitationCheck:
    path: str
    start_line: int
    end_line: int
    verified: bool
    reason: str = ""
    snippet: str = ""
    missing_identifiers: list[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        return asdict(self)


def extract_identifiers(text: str) -> list[str]:
    out: list[str] = []
    for span in _BACKTICK_RE.findall(text):
        for ident in _IDENT_RE.findall(span):
            if ident not in out:
                out.append(ident)
    return out


def _normalize(raw: dict) -> tuple[str, int, int] | None:
    path = str(raw.get("path") or raw.get("file") or "").replace("\\", "/").strip()
    while path.startswith("./"):
        path = path[2:]
    path = path.lstrip("/")
    if not path:
        return None
    start = raw.get("start_line", raw.get("start", raw.get("line")))
    end = raw.get("end_line", raw.get("end", start))
    try:
        s = int(start)
        e = int(end if end is not None else start)
    except (TypeError, ValueError):
        return None
    if s < 1:
        s = 1
    if e < s:
        e = s
    return path, s, e


def collect_citations(raw_citations: object, answer_text: str = "") -> list[dict]:
    """合并结构化 citations 与正文里的 [path:start-end] 标记，去重保序。"""
    merged: list[dict] = []
    seen: set[tuple[str, int, int]] = set()

    def add(path: str, s: int, e: int) -> None:
        key = (path, s, e)
        if key not in seen:
            seen.add(key)
            merged.append({"path": path, "start_line": s, "end_line": e})

    if isinstance(raw_citations, list):
        for item in raw_citations:
            if isinstance(item, dict):
                norm = _normalize(item)
                if norm:
                    add(*norm)
            elif isinstance(item, str):
                m = _INLINE_CITE_RE.search(item)
                if m:
                    s = int(m.group(2))
                    e = int(m.group(3) or s)
                    add(m.group(1), s, e)
    for m in _INLINE_CITE_RE.finditer(answer_text or ""):
        s = int(m.group(2))
        e = int(m.group(3) or s)
        add(m.group(1), s, e)
    return merged


def verify_citations(
    raw_citations: object,
    answer_text: str,
    evidence: list[Evidence],
    file_lines: dict[str, int],
) -> list[CitationCheck]:
    citations = collect_citations(raw_citations, answer_text)
    identifiers = extract_identifiers(answer_text) if len(citations) == 1 else []
    checks: list[CitationCheck] = []

    for cite in citations:
        path, s, e = cite["path"], cite["start_line"], cite["end_line"]
        if path not in file_lines:
            checks.append(CitationCheck(path, s, e, False, "文件不在索引中"))
            continue
        total = file_lines[path]
        if not (1 <= s <= e <= total):
            checks.append(CitationCheck(path, s, e, False, f"行号超出文件范围（该文件共 {total} 行）"))
            continue
        matched = [ev for ev in evidence if ev.overlaps(path, s, e)]
        if not matched:
            checks.append(CitationCheck(path, s, e, False, "引用区间不在本次会话实际读取的证据范围内"))
            continue
        text = "\n".join(ev.text for ev in matched if ev.text)
        missing = [ident for ident in identifiers if ident not in text] if identifiers and text else []
        checks.append(
            CitationCheck(
                path=path,
                start_line=s,
                end_line=e,
                verified=True,
                reason="",
                snippet=text[:300],
                missing_identifiers=missing,
            )
        )
    return checks

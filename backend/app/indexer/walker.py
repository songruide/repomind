"""仓库遍历：目录剪枝、.gitignore 过滤、语言识别。"""

from __future__ import annotations

import fnmatch
import os
from dataclasses import dataclass
from pathlib import Path

from app.core.config import settings

# 只索引这些语言；其余扩展名直接跳过
LANG_BY_EXT: dict[str, str] = {
    ".py": "python",
    ".pyi": "python",
    ".ts": "typescript",
    ".mts": "typescript",
    ".cts": "typescript",
    ".tsx": "typescript",
    ".js": "javascript",
    ".jsx": "javascript",
    ".mjs": "javascript",
    ".cjs": "javascript",
    ".vue": "vue",
    ".md": "markdown",
    ".mdx": "markdown",
}

DEFAULT_EXCLUDE_DIRS = {
    ".git",
    ".hg",
    ".svn",
    "node_modules",
    ".venv",
    "venv",
    "env",
    "__pycache__",
    "dist",
    "build",
    "target",
    ".next",
    ".nuxt",
    ".output",
    ".turbo",
    ".cache",
    ".parcel-cache",
    ".pytest_cache",
    ".mypy_cache",
    ".ruff_cache",
    ".tox",
    "coverage",
    "htmlcov",
    ".idea",
    ".vscode",
    ".history",
    ".workbuddy-ai",
    ".docker-config",
    "site-packages",
    ".uv-cache",
    "wheelhouse",
    "outputs",
    ".claude",
    ".codex",
    ".agents",
    ".cursor",
}


@dataclass(frozen=True)
class SourceFile:
    path: str  # 相对仓库根目录，统一 /
    abs_path: Path
    lang: str
    size: int


class GitIgnore:
    """解析仓库根目录 .gitignore 的常用子集：注释、空行、!取反、目录/、通配符、**/ 前缀。"""

    def __init__(self, root: Path) -> None:
        self.rules: list[tuple[str, bool, bool, bool]] = []  # (pattern, negated, dir_only, anchored)
        gi = root / ".gitignore"
        if not gi.is_file():
            return
        try:
            content = gi.read_text(encoding="utf-8", errors="replace")
        except OSError:  # pragma: no cover
            return
        for raw in content.splitlines():
            line = raw.strip()
            if not line or line.startswith("#"):
                continue
            negated = line.startswith("!")
            if negated:
                line = line[1:].strip()
            dir_only = line.endswith("/")
            if dir_only:
                line = line.rstrip("/")
            if not line:
                continue
            anchored = line.startswith("/") or "/" in line
            pattern = line.lstrip("/")
            self.rules.append((pattern, negated, dir_only, anchored))

    @staticmethod
    def _match(pattern: str, rel: str, name: str) -> bool:
        candidates = [pattern]
        if pattern.startswith("**/"):
            candidates.append(pattern[3:])
        for pat in candidates:
            if "/" in pat:
                if fnmatch.fnmatchcase(rel, pat):
                    return True
                # 目录被忽略时，目录下的文件同样忽略
                if fnmatch.fnmatchcase(rel, pat.rstrip("/") + "/*"):
                    return True
            else:
                if fnmatch.fnmatchcase(name, pat) or fnmatch.fnmatchcase(rel, pat):
                    return True
        return False

    def is_ignored(self, rel_posix: str, is_dir: bool) -> bool:
        ignored = False
        name = rel_posix.rsplit("/", 1)[-1]
        for pattern, negated, dir_only, _anchored in self.rules:
            if dir_only and not is_dir:
                continue
            if self._match(pattern, rel_posix, name):
                ignored = not negated
        return ignored


def detect_lang(path: Path) -> str | None:
    return LANG_BY_EXT.get(path.suffix.lower())


def iter_files(root: Path, max_bytes: int | None = None) -> list[SourceFile]:
    root = root.resolve()
    limit = settings.max_file_bytes if max_bytes is None else max_bytes
    gitignore = GitIgnore(root)
    result: list[SourceFile] = []
    for dirpath, dirnames, filenames in os.walk(root):
        current = Path(dirpath)
        rel_dir = current.relative_to(root).as_posix()
        rel_prefix = "" if rel_dir == "." else rel_dir + "/"

        kept_dirs = []
        for d in sorted(dirnames):
            if d in DEFAULT_EXCLUDE_DIRS or d.startswith("."):
                continue
            rel = rel_prefix + d
            if gitignore.is_ignored(rel, is_dir=True):
                continue
            kept_dirs.append(d)
        dirnames[:] = kept_dirs

        for fname in sorted(filenames):
            abs_path = current / fname
            rel = rel_prefix + fname
            lang = detect_lang(abs_path)
            if lang is None:
                continue
            if gitignore.is_ignored(rel, is_dir=False):
                continue
            try:
                size = abs_path.stat().st_size
            except OSError:  # pragma: no cover
                continue
            if size == 0 or size > limit:
                continue
            result.append(SourceFile(path=rel, abs_path=abs_path, lang=lang, size=size))
    result.sort(key=lambda f: f.path)
    return result

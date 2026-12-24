"""仓库来源解析：本地路径或 Git URL（浅克隆到 data/clones）。"""

from __future__ import annotations

import re
import subprocess
from pathlib import Path

from app.core.config import settings


class SourceError(ValueError):
    pass


def git_head(path: Path) -> str | None:
    try:
        out = subprocess.run(
            ["git", "-C", str(path), "rev-parse", "HEAD"],
            capture_output=True,
            text=True,
            timeout=8,
        )
    except Exception:  # pragma: no cover - 没有 git 或超时
        return None
    if out.returncode != 0:
        return None
    return out.stdout.strip() or None


def _slugify(source: str) -> str:
    tail = source.rstrip("/").split("/")[-1].removesuffix(".git")
    slug = re.sub(r"[^A-Za-z0-9_.-]+", "_", tail).strip("_")
    return slug or "repo"


def resolve_source(source: str) -> tuple[Path, str | None]:
    """返回 (本地仓库目录, commit_sha)。URL 会浅克隆到 data/clones/<slug>。"""
    raw = source.strip()
    if not raw:
        raise SourceError("source 不能为空")

    if re.match(r"^(https?://|git@)", raw):
        clones_dir = settings.data_dir / "clones"
        clones_dir.mkdir(parents=True, exist_ok=True)
        dest = clones_dir / _slugify(raw)
        if not (dest / ".git").exists():
            proc = subprocess.run(
                ["git", "clone", "--depth", "1", raw, str(dest)],
                capture_output=True,
                text=True,
                timeout=180,
            )
            if proc.returncode != 0:
                raise SourceError(f"git clone 失败：{(proc.stderr or proc.stdout).strip()[:300]}")
        return dest, git_head(dest)

    path = Path(raw).expanduser().resolve()
    if not path.is_dir():
        raise SourceError(f"本地路径不存在或不是目录：{raw}")
    return path, git_head(path)


def local_repo_path(repo) -> Path:
    """取仓库在本机的目录：本地路径直接返回；Git URL 返回浅克隆目录。"""
    raw = str(repo.source).strip()
    if re.match(r"^(https?://|git@)", raw):
        return settings.data_dir / "clones" / _slugify(raw)
    return Path(raw).expanduser().resolve()

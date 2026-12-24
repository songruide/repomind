from __future__ import annotations

from pathlib import Path

from app.core.embeddings import EmbeddingClient
from app.db.base import SessionLocal, init_db
from app.db.models import Edge, File, Repo, Symbol
from app.indexer.pipeline import index_repo
from app.retrieval.bm25 import search_bm25
from app.retrieval.service import search_chunks
from tests.fakes import FakeEmbedder

AUTH_PY = '''import hashlib

from .models import User


class UserService:
    """用户服务：负责登录与密码校验。"""

    def __init__(self, repo: str = "default") -> None:
        self.repo = repo

    def login(self, username: str, password: str) -> bool:
        """校验用户登录信息。"""
        user = User(id=1, name=username)
        return user.name == username and self.check_password(password)

    def check_password(self, password: str) -> bool:
        return len(password) >= 8


def hash_password(raw: str) -> str:
    """把明文密码转换为摘要。"""
    return hashlib.sha256(raw.encode()).hexdigest()
'''

MODELS_PY = '''from dataclasses import dataclass


@dataclass
class User:
    """用户模型。"""

    id: int
    name: str
'''

API_PY = '''from pkg.auth import UserService


def login_view(username: str, password: str) -> bool:
    service = UserService()
    return service.login(username, password)
'''

API_TS = '''export function request<T>(url: string): Promise<T> {
  return fetch(url).then((r) => r.json())
}

export interface ApiError {
  code: number
  message: string
}
'''

STORE_TS = '''import { request } from './api'

export class Store {
  private items: string[] = []

  async load(url: string): Promise<void> {
    this.items = await request<string[]>(url)
  }
}

export const useStore = (name: string) => {
  return name.trim()
}
'''

APP_VUE = '''<script setup lang="ts">
import { useStore } from './store'

const count = ref(0)

function inc() {
  count.value += 1
}
</script>

<template>
  <button @click="inc">{{ count }}</button>
</template>
'''

README_MD = '''# 示例仓库

这是用来验证索引管线的示例项目。

## 功能

- 用户登录：校验用户名与密码。
- 生成演示文稿：导出 PPTX 文件。

## 运行

```bash
make dev
```
'''


def make_sample_repo(root: Path) -> Path:
    repo = root / "sample"
    (repo / "pkg").mkdir(parents=True)
    (repo / "web").mkdir(parents=True)
    (repo / "ignored_dir").mkdir(parents=True)

    (repo / ".gitignore").write_text("ignored_dir/\n*.gen.py\n", encoding="utf-8")
    (repo / "README.md").write_text(README_MD, encoding="utf-8")
    (repo / "pkg" / "__init__.py").write_text('"""示例包。"""\n', encoding="utf-8")
    (repo / "pkg" / "models.py").write_text(MODELS_PY, encoding="utf-8")
    (repo / "pkg" / "auth.py").write_text(AUTH_PY, encoding="utf-8")
    (repo / "pkg" / "api.py").write_text(API_PY, encoding="utf-8")
    (repo / "pkg" / "legacy.gen.py").write_text("def legacy():\n    return 2\n", encoding="utf-8")
    (repo / "web" / "api.ts").write_text(API_TS, encoding="utf-8")
    (repo / "web" / "store.ts").write_text(STORE_TS, encoding="utf-8")
    (repo / "web" / "App.vue").write_text(APP_VUE, encoding="utf-8")
    (repo / "ignored_dir" / "secret.py").write_text("def secret():\n    return 1\n", encoding="utf-8")
    (repo / "binary.py").write_bytes(b"\x00\x01def broken():\n    pass\n")
    return repo


def _index(tmp_path: Path, embedder=None) -> tuple[int, dict]:
    init_db()
    repo_dir = make_sample_repo(tmp_path)
    with SessionLocal() as db:
        repo = Repo(name="sample", source=str(repo_dir), status="pending", stats_json={})
        db.add(repo)
        db.commit()
        db.refresh(repo)
        stats = index_repo(db, repo, repo_dir, embedder=embedder)
        return repo.id, stats


def test_index_symbols_lines_and_edges(tmp_path: Path) -> None:
    repo_id, stats = _index(tmp_path, embedder=FakeEmbedder())
    assert stats["files_indexed"] == 8
    assert stats["files_skipped"] == 1  # binary.py 含 NUL 被跳过
    assert stats["embeddings"] == stats["chunks"] > 0
    assert stats["parse_failures"] == 0

    with SessionLocal() as db:
        files = {f.path for f in db.query(File).filter(File.repo_id == repo_id)}
        assert "pkg/legacy.gen.py" not in files  # .gitignore 生效
        assert "ignored_dir/secret.py" not in files
        assert "binary.py" not in files

        syms = {
            s.qualname: s
            for s in db.query(Symbol).filter(Symbol.repo_id == repo_id)
        }
        user = syms["User"]
        assert (user.kind, user.start_line, user.end_line) == ("class", 4, 9)
        assert user.docstring == "用户模型。"

        svc = syms["UserService"]
        assert (svc.kind, svc.start_line, svc.end_line) == ("class", 6, 18)
        assert "用户服务" in (svc.docstring or "")

        login = syms["UserService.login"]
        assert (login.kind, login.start_line, login.end_line) == ("method", 12, 15)
        assert login.parent_id == svc.id
        assert "username: str" in (login.signature or "")

        hp = syms["hash_password"]
        assert (hp.kind, hp.start_line, hp.end_line) == ("function", 21, 23)

        # TS 与 Vue
        assert syms["Store"].start_line == 3 and syms["Store"].end_line == 9
        assert syms["Store.load"].start_line == 6
        assert syms["useStore"].kind == "function" and syms["useStore"].start_line == 11
        assert syms["inc"].start_line == 6 and syms["inc"].end_line == 8
        assert syms["ApiError"].kind == "interface"

        edges = db.query(Edge).filter(Edge.repo_id == repo_id).all()
        by_id = {f.id: f.path for f in db.query(File).filter(File.repo_id == repo_id)}
        pairs = {(by_id[e.src_file_id], by_id[e.dst_file_id]) for e in edges}
        assert pairs == {
            ("pkg/auth.py", "pkg/models.py"),
            ("pkg/api.py", "pkg/auth.py"),
            ("web/store.ts", "web/api.ts"),
            ("web/App.vue", "web/store.ts"),
        }


def test_bm25_search_chinese_and_identifier(tmp_path: Path) -> None:
    repo_id, _ = _index(tmp_path, embedder=None)
    with SessionLocal() as db:
        hits = search_bm25(db, repo_id, "用户登录", k=5)
        assert hits and hits[0].path in {"pkg/auth.py", "README.md"}
        assert any(h.path == "pkg/auth.py" and h.qualname == "UserService.login" for h in hits)

        hits = search_bm25(db, repo_id, "hash_password", k=3)
        assert hits[0].qualname == "hash_password"

        hits = search_bm25(db, repo_id, "导出 PPTX", k=5)
        assert any(h.path == "README.md" and h.kind == "doc" for h in hits)

        hits = search_bm25(db, repo_id, "用户", k=10, lang="markdown")
        assert hits and all(h.path == "README.md" for h in hits)

        hits = search_bm25(db, repo_id, "request", k=10, path_glob="web/*", kind="symbol")
        assert hits and all(h.path.startswith("web/") and h.kind == "symbol" for h in hits)

        assert search_bm25(db, repo_id, "   ", k=3) == []
        assert search_bm25(db, repo_id, "zzzz_not_exist_token", k=3) == []


def test_vector_and_hybrid_search(tmp_path: Path) -> None:
    repo_id, _ = _index(tmp_path, embedder=FakeEmbedder())
    with SessionLocal() as db:
        vec = search_chunks(db, repo_id, "用户登录校验", k=5, strategy="vector", embedder=FakeEmbedder())
        assert not vec.degraded
        assert any(h.path == "pkg/auth.py" for h in vec.results)

        hybrid = search_chunks(db, repo_id, "用户登录校验", k=5, strategy="hybrid", embedder=FakeEmbedder())
        assert not hybrid.degraded
        assert hybrid.results
        assert any(h.bm25_rank is not None for h in hybrid.results)
        assert any(h.vector_rank is not None for h in hybrid.results)


def test_hybrid_degrades_to_bm25_without_key(tmp_path: Path) -> None:
    repo_id, stats = _index(tmp_path, embedder=None)
    assert stats["embeddings"] == 0
    with SessionLocal() as db:
        out = search_chunks(
            db,
            repo_id,
            "用户登录",
            k=5,
            strategy="hybrid",
            embedder=EmbeddingClient(api_key=""),
        )
        assert out.degraded is True
        assert "EMBEDDING_API_KEY" in out.message
        assert out.results and out.results[0].bm25_rank == 1

        out_vec = search_chunks(
            db, repo_id, "用户登录", k=5, strategy="vector", embedder=EmbeddingClient(api_key="")
        )
        assert out_vec.degraded is True and out_vec.results == []

from __future__ import annotations

import json
from pathlib import Path

from app.agent.tools import execute_tool
from app.db.base import SessionLocal, init_db
from app.db.models import Repo
from app.indexer.pipeline import index_repo
from tests.fakes import FakeEmbedder
from tests.test_indexer import make_sample_repo


def _setup(tmp_path: Path) -> int:
    init_db()
    repo_dir = make_sample_repo(tmp_path)
    with SessionLocal() as db:
        repo = Repo(name="sample", source=str(repo_dir), status="pending", stats_json={})
        db.add(repo)
        db.commit()
        db.refresh(repo)
        index_repo(db, repo, repo_dir, embedder=FakeEmbedder())
        return repo.id


def test_read_file_and_path_guard(tmp_path: Path) -> None:
    repo_id = _setup(tmp_path)
    with SessionLocal() as db:
        repo = db.get(Repo, repo_id)
        res = execute_tool(db, repo, "read_file", {"path": "pkg/auth.py", "start_line": 12, "end_line": 15})
        assert res.ok
        assert "12:     def login" in res.content
        assert res.evidence[0].start_line == 12 and res.evidence[0].end_line == 15

        bad = execute_tool(db, repo, "read_file", {"path": "../outside.py", "start_line": 1, "end_line": 2})
        assert bad.ok is False and "不存在" in bad.content

        oob = execute_tool(db, repo, "read_file", {"path": "pkg/auth.py", "start_line": 999, "end_line": 1000})
        assert oob.ok is False


def test_grep_references_tree(tmp_path: Path) -> None:
    repo_id = _setup(tmp_path)
    with SessionLocal() as db:
        repo = db.get(Repo, repo_id)
        grep = execute_tool(db, repo, "grep", {"pattern": "check_password", "glob": "*.py"})
        assert grep.ok
        assert "pkg/auth.py:15:" in grep.content and "pkg/auth.py:17:" in grep.content
        assert all(ev.source == "grep" for ev in grep.evidence)

        refs = execute_tool(db, repo, "references", {"symbol": "User"})
        assert refs.ok
        assert "pkg/models.py:4-9" in refs.content
        assert "pkg/auth.py:14:" in refs.content

        refs2 = execute_tool(db, repo, "references", {"symbol": "UserService.login"})
        assert refs2.ok and "pkg/auth.py:12-15" in refs2.content

        tree = execute_tool(db, repo, "tree", {})
        assert tree.ok and "pkg/" in tree.content and "web/" in tree.content

        unknown = execute_tool(db, repo, "no_such_tool", {})
        assert unknown.ok is False

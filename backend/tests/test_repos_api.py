from __future__ import annotations

import time
from pathlib import Path

from fastapi.testclient import TestClient

from app.main import app


def _make_repo(tmp_path: Path) -> Path:
    repo = tmp_path / "mini"
    repo.mkdir()
    (repo / "app.py").write_text(
        'def hello(name: str) -> str:\n    """向用户打招呼。"""\n    return f"hi {name}"\n',
        encoding="utf-8",
    )
    return repo


def test_repos_lifecycle_and_search(tmp_path: Path) -> None:
    repo_dir = _make_repo(tmp_path)
    with TestClient(app) as client:
        created = client.post("/api/v1/repos", json={"source": str(repo_dir), "name": "mini"})
        assert created.status_code == 201, created.text
        repo_id = created.json()["id"]

        # TestClient 会同步执行后台任务，稍等状态就绪
        detail = None
        for _ in range(30):
            detail = client.get(f"/api/v1/repos/{repo_id}").json()
            if detail["status"] in ("ready", "failed"):
                break
            time.sleep(0.1)
        assert detail is not None and detail["status"] == "ready", detail
        assert detail["stats"]["files_indexed"] == 1
        assert detail["stats"]["symbols"] == 1

        listed = client.get("/api/v1/repos").json()
        assert any(r["id"] == repo_id for r in listed)

        resp = client.post(f"/api/v1/repos/{repo_id}/search", json={"query": "打招呼", "k": 3})
        assert resp.status_code == 200, resp.text
        body = resp.json()
        assert body["degraded"] is True  # 测试环境没有 Embedding Key，自动降级
        assert body["results"] and body["results"][0]["path"] == "app.py"
        assert body["results"][0]["start_line"] == 1

        assert client.get("/api/v1/repos/999999").status_code == 404
        assert client.post("/api/v1/repos", json={"source": str(tmp_path / "nope")}).status_code == 400
        assert client.post("/api/v1/repos/999999/search", json={"query": "x"}).status_code == 404

        deleted = client.delete(f"/api/v1/repos/{repo_id}")
        assert deleted.status_code == 200
        assert client.get(f"/api/v1/repos/{repo_id}").status_code == 404

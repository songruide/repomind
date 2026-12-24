from fastapi.testclient import TestClient

from app.main import app


def test_root_and_health() -> None:
    with TestClient(app) as client:
        root = client.get("/")
        assert root.status_code == 200
        assert root.json()["name"] == "RepoMind"

        resp = client.get("/api/v1/health")
        assert resp.status_code == 200
        data = resp.json()
        assert data["status"] == "ok"
        assert data["db"] == "ok"
        assert data["fts5"] is True

        expected = {
            "repos",
            "files",
            "symbols",
            "edges",
            "chunks",
            "chunk_vecs",
            "conversations",
            "messages",
            "eval_runs",
            "eval_items",
            "chunks_fts",
        }
        assert expected <= set(data["tables"])

from __future__ import annotations

import json
import time
from pathlib import Path

from fastapi.testclient import TestClient

from app.db.base import SessionLocal
from app.db.models import Conversation, Message
from app.main import app
from tests.fakes import FakeLLM


def _sse_events(body: str) -> list[dict]:
    events = []
    for line in body.splitlines():
        if line.startswith("data: "):
            events.append(json.loads(line[6:]))
    return events


def _make_repo(tmp_path: Path) -> Path:
    repo = tmp_path / "mini_chat"
    repo.mkdir()
    (repo / "app.py").write_text(
        'def hello(name: str) -> str:\n    """向用户打招呼。"""\n    return f"hi {name}"\n',
        encoding="utf-8",
    )
    return repo


def test_chat_sse_stream_and_persistence(tmp_path: Path, monkeypatch) -> None:
    script = [
        json.dumps({"action": "read_file", "args": {"path": "app.py", "start_line": 1, "end_line": 3}, "thought": "读文件"}),
        json.dumps(
            {
                "action": "answer",
                "args": {
                    "answer": "`hello` 会返回带名字的问候语。",
                    "citations": [{"path": "app.py", "start_line": 1, "end_line": 3}],
                },
                "thought": "作答",
            },
            ensure_ascii=False,
        ),
    ]
    fake = FakeLLM(script)
    monkeypatch.setattr("app.api.v1.chat.get_llm_client", lambda: fake)

    repo_dir = _make_repo(tmp_path)
    with TestClient(app) as client:
        created = client.post("/api/v1/repos", json={"source": str(repo_dir), "name": "mini_chat"})
        assert created.status_code == 201
        repo_id = created.json()["id"]
        for _ in range(30):
            detail = client.get(f"/api/v1/repos/{repo_id}").json()
            if detail["status"] in ("ready", "failed"):
                break
            time.sleep(0.1)
        assert detail["status"] == "ready"

        resp = client.post(f"/api/v1/repos/{repo_id}/chat", json={"question": "hello 是做什么的？"})
        assert resp.status_code == 200
        events = _sse_events(resp.text)
        types = [e["type"] for e in events]
        assert types[0] == "conversation"
        assert "step" in types and "citation_check" in types and "answer" in types and types[-1] == "done"
        answer_ev = next(e for e in events if e["type"] == "answer")
        assert answer_ev["citations"][0]["verified"] is True
        done_ev = events[-1]
        assert done_ev["steps"] == 2 and done_ev["unverified"] == 0

        conv_id = events[0]["conversation_id"]
        with SessionLocal() as db:
            conv = db.get(Conversation, conv_id)
            assert conv is not None and conv.repo_id == repo_id
            msgs = db.query(Message).filter(Message.conversation_id == conv_id).order_by(Message.id).all()
            assert [m.role for m in msgs] == ["user", "assistant"]
            assert msgs[1].citations_json[0]["verified"] is True
            assert len(msgs[1].trace_json) == 1

        # 继续同一会话
        fake2 = FakeLLM(
            [json.dumps({"action": "answer", "args": {"answer": "证据不足。", "citations": []}, "thought": "x"}, ensure_ascii=False)]
        )
        monkeypatch.setattr("app.api.v1.chat.get_llm_client", lambda: fake2)
        resp2 = client.post(
            f"/api/v1/repos/{repo_id}/chat", json={"question": "还有什么？", "conversation_id": conv_id}
        )
        assert resp2.status_code == 200
        events2 = _sse_events(resp2.text)
        assert events2[0]["conversation_id"] == conv_id
        with SessionLocal() as db:
            assert db.query(Message).filter(Message.conversation_id == conv_id).count() == 4

        assert client.post("/api/v1/repos/999999/chat", json={"question": "x"}).status_code == 404

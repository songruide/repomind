from __future__ import annotations

import json
from pathlib import Path

from app.agent.loop import AgentRunner, parse_decision
from app.db.base import SessionLocal, init_db
from app.db.models import Repo
from app.indexer.pipeline import index_repo
from tests.fakes import FakeEmbedder, FakeLLM
from tests.test_indexer import make_sample_repo


def _decision(action: str, args: dict, thought: str = "") -> str:
    return json.dumps({"action": action, "args": args, "thought": thought}, ensure_ascii=False)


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


def test_parse_decision_handles_fences_and_garbage() -> None:
    assert parse_decision('```json\n{"action": "tree", "args": {}}\n```')["action"] == "tree"
    assert parse_decision("prefix {\"action\": \"answer\", \"args\": {\"answer\": \"x\"}} suffix")["action"] == "answer"
    assert parse_decision("not json") is None
    assert parse_decision('{"action": "rm_rf", "args": {}}') is None


def test_agent_happy_path_with_verified_citations(tmp_path: Path) -> None:
    repo_id = _setup(tmp_path)
    script = [
        _decision("search_code", {"query": "用户登录"}, "先检索登录相关代码"),
        _decision("read_file", {"path": "pkg/auth.py", "start_line": 12, "end_line": 15}, "读取 login 方法"),
        _decision(
            "answer",
            {
                "answer": "登录校验在 `UserService.login` 中完成，会调用 `check_password` 校验密码长度。",
                "citations": [{"path": "pkg/auth.py", "start_line": 12, "end_line": 15}],
            },
            "给出结论",
        ),
    ]
    llm = FakeLLM(script)
    events: list[dict] = []
    with SessionLocal() as db:
        repo = db.get(Repo, repo_id)
        runner = AgentRunner(db, repo, llm=llm, embedder=FakeEmbedder(), emit=events.append)
        result = runner.run("用户登录是怎么校验的？")

    assert [t.action for t in result.trace] == ["search_code", "read_file"]
    assert result.steps == 3
    assert result.repaired is False and result.unverified_count == 0
    assert len(result.citations) == 1 and result.citations[0]["verified"] is True
    assert "未通过校验" not in result.answer
    assert result.evidence_count >= 2
    types = [e["type"] for e in events]
    assert types.count("step") == 2 and "citation_check" in types and "answer" in types
    assert events[-1]["type"] == "answer" and events[-1]["citations"][0]["verified"] is True


def test_agent_repairs_bad_citation(tmp_path: Path) -> None:
    repo_id = _setup(tmp_path)
    script = [
        _decision("read_file", {"path": "pkg/auth.py", "start_line": 12, "end_line": 15}, "读方法"),
        _decision(
            "answer",
            {
                "answer": "登录在 login 方法里。",
                "citations": [{"path": "pkg/auth.py", "start_line": 1, "end_line": 3}],
            },
            "先给出答案",
        ),
        _decision(
            "answer",
            {
                "answer": "登录在 `UserService.login` 中完成，会校验用户名并调用 `check_password`。",
                "citations": [{"path": "pkg/auth.py", "start_line": 12, "end_line": 15}],
            },
            "按证据修正引用",
        ),
    ]
    llm = FakeLLM(script)
    with SessionLocal() as db:
        repo = db.get(Repo, repo_id)
        runner = AgentRunner(db, repo, llm=llm, embedder=FakeEmbedder())
        result = runner.run("用户登录是怎么校验的？")

    assert result.repaired is True
    assert llm.calls == 3
    assert result.unverified_count == 0
    assert result.citations[0]["verified"] is True
    assert "check_password" in result.answer
    # 修复提示里应包含失败原因与已读证据
    repair_prompt = llm.messages_log[-1][-1]["content"]
    assert "未通过校验" in repair_prompt and "pkg/auth.py:12-15" in repair_prompt


def test_agent_marks_unverified_when_repair_fails(tmp_path: Path) -> None:
    repo_id = _setup(tmp_path)
    bad_answer = _decision(
        "answer",
        {"answer": "登录在 login 方法里。", "citations": [{"path": "pkg/auth.py", "start_line": 1, "end_line": 3}]},
    )
    script = [
        _decision("read_file", {"path": "pkg/auth.py", "start_line": 12, "end_line": 15}, "读方法"),
        bad_answer,
        bad_answer,
    ]
    llm = FakeLLM(script)
    with SessionLocal() as db:
        repo = db.get(Repo, repo_id)
        runner = AgentRunner(db, repo, llm=llm, embedder=FakeEmbedder())
        result = runner.run("用户登录是怎么校验的？")

    assert result.repaired is True
    assert result.unverified_count == 1
    assert result.citations[0]["verified"] is False
    assert "未通过校验" in result.answer


def test_agent_force_answers_after_max_steps(tmp_path: Path) -> None:
    repo_id = _setup(tmp_path)
    script = [
        _decision("search_code", {"query": "登录"}),
        _decision("search_code", {"query": "密码"}),
        _decision("answer", {"answer": "证据不足，仅能确认登录相关代码在 pkg/auth.py。", "citations": []}),
    ]
    llm = FakeLLM(script)
    with SessionLocal() as db:
        repo = db.get(Repo, repo_id)
        runner = AgentRunner(db, repo, llm=llm, embedder=FakeEmbedder(), max_steps=2)
        result = runner.run("登录怎么实现？")

    assert result.steps == 2
    assert len(result.trace) == 2
    assert llm.calls == 3
    assert "证据不足" in result.answer
    # 强制回答的提示里应明确不能继续调工具
    assert "不能再调用工具" in llm.messages_log[-1][-1]["content"]


def test_agent_recovers_from_invalid_json(tmp_path: Path) -> None:
    repo_id = _setup(tmp_path)
    script = [
        "这不是 JSON",
        _decision("read_file", {"path": "pkg/auth.py", "start_line": 12, "end_line": 15}, "读方法"),
        _decision(
            "answer",
            {"answer": "登录在 `UserService.login`。", "citations": [{"path": "pkg/auth.py", "start_line": 12, "end_line": 15}]},
        ),
    ]
    llm = FakeLLM(script)
    with SessionLocal() as db:
        repo = db.get(Repo, repo_id)
        runner = AgentRunner(db, repo, llm=llm, embedder=FakeEmbedder())
        result = runner.run("登录怎么实现？")

    assert result.trace[0].action == "invalid"
    assert result.citations[0]["verified"] is True
    assert result.steps == 3

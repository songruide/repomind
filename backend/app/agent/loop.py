"""Agent 问答循环：LLM 决策 → 执行只读工具 → 回填观测 → 输出答案 → 引用校验（失败则修复一次）。"""

from __future__ import annotations

import json
import re
import time
from dataclasses import dataclass, field
from typing import Callable

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.agent.citation import CitationCheck, collect_citations, verify_citations
from app.agent.evidence import Evidence
from app.agent.prompts import build_repair_prompt, build_system_prompt, dump_decision
from app.agent.tools import TOOL_NAMES, execute_tool
from app.core.config import settings
from app.core.embeddings import EmbeddingClient
from app.core.llm import LLMClient, LLMResponse, get_llm_client
from app.db.models import File, Repo

MAX_OBS_CHARS = 1800
MAX_TOTAL_OBS_CHARS = 12000
TRIM_FLOOR_CHARS = 300


@dataclass
class AgentStep:
    step: int
    action: str
    args: dict
    thought: str = ""
    ok: bool = True
    latency_ms: float = 0.0
    observation: str = ""


@dataclass
class AgentResult:
    answer: str
    citations: list[dict]
    trace: list[AgentStep]
    steps: int
    usage: dict
    repaired: bool = False
    unverified_count: int = 0
    evidence_count: int = 0


def parse_decision(text: str) -> dict | None:
    if not text:
        return None
    raw = text.strip()
    raw = re.sub(r"^```(?:json)?\s*", "", raw)
    raw = re.sub(r"\s*```$", "", raw).strip()
    obj = None
    try:
        obj = json.loads(raw)
    except json.JSONDecodeError:
        match = re.search(r"\{.*\}", raw, flags=re.S)
        if match:
            try:
                obj = json.loads(match.group(0))
            except json.JSONDecodeError:
                obj = None
    if not isinstance(obj, dict):
        return None
    action = obj.get("action") or obj.get("tool") or obj.get("name")
    if not isinstance(action, str) or action not in TOOL_NAMES:
        return None
    args = obj.get("args") or obj.get("arguments")
    if not isinstance(args, dict):
        args = {}
    if not args:
        # 兼容模型把参数平铺在顶层的情况（如 {"action":"answer","answer":"...","citations":[...]}）
        for k, v in obj.items():
            if k not in ("action", "tool", "name", "thought", "reason", "args", "arguments"):
                args[k] = v
    thought = obj.get("thought") or obj.get("reason") or ""
    return {"action": action.strip(), "args": args, "thought": str(thought)}


class AgentRunner:
    def __init__(
        self,
        db: Session,
        repo: Repo,
        llm: LLMClient | None = None,
        embedder: EmbeddingClient | None = None,
        max_steps: int | None = None,
        emit: Callable[[dict], None] | None = None,
    ) -> None:
        self.db = db
        self.repo = repo
        self.llm = llm or get_llm_client()
        self.embedder = embedder
        self.max_steps = max_steps or settings.agent_max_steps
        self.emit = emit or (lambda _ev: None)
        self.evidence: list[Evidence] = []
        self.trace: list[AgentStep] = []
        self.usage = {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0}

    # ---- helpers -----------------------------------------------------------
    def _chat(self, messages: list[dict]) -> LLMResponse:
        resp = self.llm.chat(messages, temperature=0.0, max_tokens=1800, json_mode=True)
        for key in self.usage:
            try:
                self.usage[key] += int(resp.usage.get(key, 0) or 0)
            except (TypeError, ValueError):
                pass
        return resp

    def _file_lines(self) -> dict[str, int]:
        rows = self.db.execute(select(File.path, File.loc).where(File.repo_id == self.repo.id)).all()
        return {r[0]: int(r[1]) for r in rows}

    @staticmethod
    def _trim(messages: list[dict], obs_indices: list[int]) -> None:
        """观测总长超预算时，从最旧的观测开始压缩，保证上下文可控。"""
        total = sum(len(messages[i]["content"]) for i in obs_indices)
        for i in obs_indices:
            if total <= MAX_TOTAL_OBS_CHARS:
                break
            content = messages[i]["content"]
            if len(content) > TRIM_FLOOR_CHARS:
                cut = content[:TRIM_FLOOR_CHARS] + "\n…（较早的观测已压缩）"
                total -= len(content) - len(cut)
                messages[i] = {"role": "user", "content": cut}

    # ---- main loop ---------------------------------------------------------
    def run(self, question: str) -> AgentResult:
        messages: list[dict] = [
            {"role": "system", "content": build_system_prompt(self.repo.name, self.max_steps)},
            {"role": "user", "content": f"问题：{question}"},
        ]
        obs_indices: list[int] = []
        final_args: dict = {}
        steps_used = 0
        answered = False

        for step in range(1, self.max_steps + 1):
            steps_used = step
            resp = self._chat(messages)
            decision = parse_decision(resp.content)
            if decision is None:
                self.trace.append(
                    AgentStep(step, "invalid", {}, "", False, resp.latency_ms, "输出不是合法 JSON 决策")
                )
                self.emit({"type": "step", "step": step, "action": "invalid", "ok": False, "latency_ms": resp.latency_ms})
                messages.append({"role": "assistant", "content": resp.content[:800]})
                messages.append(
                    {
                        "role": "user",
                        "content": '上一条输出不是合法 JSON 决策。请只输出一个 JSON：{"action": "工具名", "args": {...}, "thought": "..."}',
                    }
                )
                continue

            action, args, thought = decision["action"], decision["args"], decision["thought"]
            if action == "answer":
                final_args = args
                answered = True
                break

            started = time.perf_counter()
            result = execute_tool(self.db, self.repo, action, args, embedder=self.embedder)
            elapsed = round((time.perf_counter() - started) * 1000, 1)
            self.evidence.extend(result.evidence)
            obs = result.content or ""
            if len(obs) > MAX_OBS_CHARS:
                obs = obs[:MAX_OBS_CHARS] + "\n…（已截断）"

            self.trace.append(
                AgentStep(step, action, args, thought, result.ok, elapsed, obs[:300])
            )
            self.emit(
                {
                    "type": "step",
                    "step": step,
                    "action": action,
                    "args": args,
                    "thought": thought,
                    "ok": result.ok,
                    "latency_ms": elapsed,
                    "observation": obs[:600],
                }
            )
            messages.append({"role": "assistant", "content": dump_decision(action, args, thought)})
            messages.append({"role": "user", "content": f"【工具 {action} 返回】\n{obs}"})
            obs_indices.append(len(messages) - 1)
            self._trim(messages, obs_indices)

        if not answered:
            # 步数用尽：不允许再调工具，基于已有证据强制给出结论
            messages.append(
                {
                    "role": "user",
                    "content": (
                        "已达到最大步数限制，不能再调用工具。请基于目前已有的证据，只输出一个 JSON："
                        '{"action": "answer", "args": {"answer": "中文回答", "citations": [{"path": "相对路径", "start_line": 1, "end_line": 2}]}, "thought": "..."}；'
                        "证据不足的部分请明确写「证据不足」。"
                    ),
                }
            )
            try:
                resp = self._chat(messages)
                decision = parse_decision(resp.content)
                if decision and decision["action"] == "answer":
                    final_args = decision["args"]
            except Exception:  # noqa: BLE001 - 兜底：返回证据不足
                final_args = {}

        answer = str(
            final_args.get("answer") or final_args.get("text") or final_args.get("content") or ""
        ).strip()
        if not answer:
            answer = "证据不足：未能在限定步数内基于已读取的代码得出结论。"
        raw_citations = final_args.get("citations") or []
        citations = collect_citations(raw_citations, answer)
        checks = verify_citations(citations, answer, self.evidence, self._file_lines())

        repaired = False
        if checks and any(not c.verified for c in checks):
            repaired = True
            checks, answer = self._repair(question, answer, checks)

        unverified = sum(1 for c in checks if not c.verified)
        if unverified:
            answer = answer.rstrip() + f"\n\n（注：有 {unverified} 条引用未通过校验，相关结论请以原文为准。）"

        result_citations = [c.to_dict() for c in checks]
        self.emit({"type": "citation_check", "citations": result_citations, "unverified": unverified, "repaired": repaired})
        self.emit({"type": "answer", "answer": answer, "citations": result_citations})

        return AgentResult(
            answer=answer,
            citations=result_citations,
            trace=self.trace,
            steps=steps_used,
            usage=dict(self.usage),
            repaired=repaired,
            unverified_count=unverified,
            evidence_count=len(self.evidence),
        )

    def _repair(self, question: str, answer: str, checks: list[CitationCheck]) -> tuple[list[CitationCheck], str]:
        """引用校验不通过时让模型基于已读证据修正一次；失败则保留原结果。"""
        prompt = build_repair_prompt(question, answer, checks, self.evidence)
        try:
            resp = self._chat(
                [
                    {"role": "system", "content": build_system_prompt(self.repo.name, self.max_steps)},
                    {"role": "user", "content": prompt},
                ]
            )
        except Exception:  # noqa: BLE001 - 修复失败保留原答案
            return checks, answer
        fixed = parse_decision(resp.content)
        if not fixed or fixed["action"] != "answer":
            return checks, answer
        f_args = fixed["args"]
        f_answer = str(f_args.get("answer") or f_args.get("text") or f_args.get("content") or "").strip()
        if not f_answer:
            return checks, answer
        f_citations = collect_citations(f_args.get("citations") or [], f_answer)
        f_checks = verify_citations(f_citations, f_answer, self.evidence, self._file_lines())
        return f_checks, f_answer

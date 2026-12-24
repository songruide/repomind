"""问答接口：POST /repos/{id}/chat，SSE 推送 Agent 步骤、引用校验与最终答案，并落库会话。"""

from __future__ import annotations

import json
import queue
import threading
from dataclasses import asdict
from typing import Iterator

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.agent.loop import AgentRunner
from app.core.llm import LLMClient, get_llm_client
from app.db.base import SessionLocal, get_db
from app.db.models import Conversation, Message, Repo

router = APIRouter(prefix="/repos", tags=["chat"])


class ChatRequest(BaseModel):
    question: str = Field(min_length=1)
    conversation_id: int | None = None


@router.post("/{repo_id}/chat")
def chat(repo_id: int, payload: ChatRequest, db: Session = Depends(get_db)) -> StreamingResponse:
    repo = db.get(Repo, repo_id)
    if repo is None:
        raise HTTPException(status_code=404, detail="仓库不存在")
    if repo.status != "ready":
        raise HTTPException(status_code=409, detail=f"仓库尚未就绪（当前状态：{repo.status}）")
    llm: LLMClient = get_llm_client()
    if not llm.configured:
        raise HTTPException(status_code=400, detail="未配置 LLM_API_KEY，无法使用问答")

    question = payload.question.strip()
    conversation_id = payload.conversation_id

    def event_stream() -> Iterator[str]:
        events: queue.Queue = queue.Queue()

        def worker() -> None:
            try:
                with SessionLocal() as s:
                    repo_local = s.get(Repo, repo_id)
                    if repo_local is None:
                        events.put({"type": "error", "message": "仓库已被删除"})
                        return
                    conv = s.get(Conversation, conversation_id) if conversation_id else None
                    if conv is None or conv.repo_id != repo_id:
                        conv = Conversation(repo_id=repo_id, title=question[:60] or "新对话")
                        s.add(conv)
                        s.commit()
                        s.refresh(conv)
                    s.add(Message(conversation_id=conv.id, role="user", content=question))
                    s.commit()
                    events.put({"type": "conversation", "conversation_id": conv.id})

                    runner = AgentRunner(s, repo_local, llm=llm, emit=events.put)
                    result = runner.run(question)

                    s.add(
                        Message(
                            conversation_id=conv.id,
                            role="assistant",
                            content=result.answer,
                            citations_json=result.citations,
                            trace_json=[asdict(t) for t in result.trace],
                            usage_json=result.usage,
                        )
                    )
                    s.commit()
                    events.put(
                        {
                            "type": "done",
                            "conversation_id": conv.id,
                            "steps": result.steps,
                            "usage": result.usage,
                            "repaired": result.repaired,
                            "unverified": result.unverified_count,
                            "evidence_count": result.evidence_count,
                        }
                    )
            except Exception as e:  # noqa: BLE001 - 把异常推给前端
                events.put({"type": "error", "message": f"问答失败：{e}"})
            finally:
                events.put(None)

        threading.Thread(target=worker, daemon=True).start()
        while True:
            ev = events.get()
            if ev is None:
                break
            yield f"data: {json.dumps(ev, ensure_ascii=False)}\n\n"

    return StreamingResponse(
        event_stream(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )

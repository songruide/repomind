"""仓库接入、索引进度、检索接口。"""

from __future__ import annotations

import json
import time
from datetime import datetime
from pathlib import Path
from typing import Iterator

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.base import SessionLocal, get_db
from app.db.models import Repo
from app.indexer.pipeline import index_repo
from app.indexer.source import SourceError, resolve_source
from app.retrieval.service import search_chunks
from app.store import fts as fts_store
from app.store import vectors as vector_store

router = APIRouter(prefix="/repos", tags=["repos"])


class RepoCreate(BaseModel):
    source: str = Field(min_length=1, description="本地仓库目录或 Git URL")
    name: str | None = None


class SearchRequest(BaseModel):
    query: str = Field(min_length=1)
    k: int = Field(default=8, ge=1, le=50)
    strategy: str = Field(default="hybrid", pattern="^(bm25|vector|hybrid)$")
    path_glob: str | None = None
    lang: str | None = None
    kind: str | None = None


def repo_to_dict(repo: Repo) -> dict:
    return {
        "id": repo.id,
        "name": repo.name,
        "source": repo.source,
        "commit_sha": repo.commit_sha,
        "status": repo.status,
        "stats": repo.stats_json or {},
        "created_at": repo.created_at.isoformat() if isinstance(repo.created_at, datetime) else None,
        "indexed_at": repo.indexed_at.isoformat() if isinstance(repo.indexed_at, datetime) else None,
    }


def _index_task(repo_id: int, path_str: str) -> None:
    """后台任务：独立会话执行索引；失败时 index_repo 已把状态记为 failed。"""
    with SessionLocal() as db:
        repo = db.get(Repo, repo_id)
        if repo is None:
            return
        try:
            index_repo(db, repo, Path(path_str))
        except Exception:  # noqa: BLE001 - 状态已落库，后台任务不再抛出
            return


@router.post("", status_code=201)
def create_repo(
    payload: RepoCreate,
    background_tasks: BackgroundTasks,
    db: Session = Depends(get_db),
) -> dict:
    try:
        local_path, commit_sha = resolve_source(payload.source)
    except SourceError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    name = (payload.name or local_path.name).strip() or local_path.name
    repo = Repo(name=name, source=payload.source, commit_sha=commit_sha, status="pending", stats_json={})
    db.add(repo)
    db.commit()
    db.refresh(repo)
    background_tasks.add_task(_index_task, repo.id, str(local_path))
    return repo_to_dict(repo)


@router.get("")
def list_repos(db: Session = Depends(get_db)) -> list[dict]:
    rows = db.execute(select(Repo).order_by(Repo.id.desc())).scalars().all()
    return [repo_to_dict(r) for r in rows]


@router.get("/{repo_id}")
def get_repo(repo_id: int, db: Session = Depends(get_db)) -> dict:
    repo = db.get(Repo, repo_id)
    if repo is None:
        raise HTTPException(status_code=404, detail="仓库不存在")
    return repo_to_dict(repo)


@router.delete("/{repo_id}")
def delete_repo(repo_id: int, db: Session = Depends(get_db)) -> dict:
    repo = db.get(Repo, repo_id)
    if repo is None:
        raise HTTPException(status_code=404, detail="仓库不存在")
    fts_store.delete_fts_for_repo(db, repo_id)
    vector_store.clear_cache(repo_id)
    db.delete(repo)
    db.commit()
    return {"deleted": repo_id}


@router.get("/{repo_id}/progress")
def repo_progress(repo_id: int, db: Session = Depends(get_db)) -> StreamingResponse:
    if db.get(Repo, repo_id) is None:
        raise HTTPException(status_code=404, detail="仓库不存在")

    def event_stream() -> Iterator[str]:
        last: str | None = None
        deadline = time.time() + 1800
        while True:
            with SessionLocal() as s:
                repo = s.get(Repo, repo_id)
                if repo is None:
                    yield 'data: {"status": "not_found"}\n\n'
                    return
                payload = {"status": repo.status, "stats": repo.stats_json or {}}
            data = json.dumps(payload, ensure_ascii=False)
            if data != last:
                yield f"data: {data}\n\n"
                last = data
            if payload["status"] in ("ready", "failed") or time.time() > deadline:
                return
            time.sleep(0.4)

    return StreamingResponse(
        event_stream(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


@router.post("/{repo_id}/search")
def search_repo(repo_id: int, payload: SearchRequest, db: Session = Depends(get_db)) -> dict:
    repo = db.get(Repo, repo_id)
    if repo is None:
        raise HTTPException(status_code=404, detail="仓库不存在")
    if repo.status != "ready":
        raise HTTPException(status_code=409, detail=f"仓库尚未就绪（当前状态：{repo.status}）")
    outcome = search_chunks(
        db,
        repo_id,
        payload.query,
        k=payload.k,
        strategy=payload.strategy,
        path_glob=payload.path_glob,
        lang=payload.lang,
        kind=payload.kind,
    )
    return {
        "repo_id": repo_id,
        "query": payload.query,
        "strategy": outcome.strategy,
        "degraded": outcome.degraded,
        "message": outcome.message,
        "results": [h.to_dict() for h in outcome.results],
    }

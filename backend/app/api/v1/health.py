"""系统健康检查：确认服务、SQLite 与 FTS5 虚表都就绪。"""

from __future__ import annotations

from fastapi import APIRouter, Depends
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.core.config import settings
from app.db.base import get_db

router = APIRouter(tags=["system"])


@router.get("/health")
def health(db: Session = Depends(get_db)) -> dict:
    db.execute(text("SELECT 1"))
    rows = db.execute(
        text("SELECT name FROM sqlite_master WHERE type IN ('table', 'view') ORDER BY name")
    ).all()
    tables = [
        r[0]
        for r in rows
        if not r[0].startswith("sqlite_") and not r[0].startswith("chunks_fts_")
    ]
    return {
        "status": "ok",
        "app": settings.app_name,
        "version": settings.app_version,
        "db": "ok",
        "fts5": "chunks_fts" in tables,
        "tables": tables,
    }

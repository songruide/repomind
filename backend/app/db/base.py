"""数据库连接、会话与建表。M0 使用单文件 SQLite + FTS5。"""

from __future__ import annotations

from collections.abc import Generator

from sqlalchemy import create_engine, event
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker

from app.core.config import settings


class Base(DeclarativeBase):
    pass


settings.data_dir.mkdir(parents=True, exist_ok=True)

engine = create_engine(
    settings.resolved_database_url,
    connect_args={"check_same_thread": False},
)

SessionLocal = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)


@event.listens_for(engine, "connect")
def _set_sqlite_pragma(dbapi_connection, _connection_record) -> None:  # pragma: no cover - 连接级钩子
    cursor = dbapi_connection.cursor()
    cursor.execute("PRAGMA foreign_keys=ON")
    cursor.execute("PRAGMA journal_mode=WAL")
    cursor.close()


def get_db() -> Generator[Session, None, None]:
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


# FTS5 虚表：trigram 分词器兼顾中文注释与英文标识符子串检索。
# chunk_id / path / lang 不参与全文匹配，只作为过滤与回表字段。
FTS_DDL = (
    """
    CREATE VIRTUAL TABLE IF NOT EXISTS chunks_fts USING fts5(
        chunk_id UNINDEXED,
        path UNINDEXED,
        lang UNINDEXED,
        body,
        tokenize = 'trigram'
    )
    """,
)


def init_db() -> None:
    """建普通表 + FTS5 虚表；可重复调用（幂等）。"""
    from app.db import models  # noqa: F401  确保模型注册到 Base.metadata

    Base.metadata.create_all(bind=engine)
    with engine.begin() as conn:
        for stmt in FTS_DDL:
            conn.exec_driver_sql(stmt)

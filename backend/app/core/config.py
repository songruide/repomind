"""应用配置：全部来自环境变量 / backend/.env，不写死任何密钥。"""

from __future__ import annotations

from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict

BACKEND_DIR = Path(__file__).resolve().parents[2]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=BACKEND_DIR / ".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    app_name: str = "RepoMind"
    app_version: str = "0.1.0"
    api_port: int = 39820

    # 数据目录：SQLite 数据库、向量文件、索引产物都放这里
    data_dir: Path = BACKEND_DIR / "data"
    database_url: str = ""

    # 对话模型（OpenAI 兼容接口，默认 DeepSeek；M2 起使用）
    llm_base_url: str = "https://api.deepseek.com"
    llm_api_key: str = ""
    llm_model: str = "deepseek-chat"

    # 向量模型（OpenAI 兼容接口，默认 DashScope；M1 起使用）
    embedding_base_url: str = "https://dashscope.aliyuncs.com/compatible-mode/v1"
    embedding_api_key: str = ""
    embedding_model: str = "text-embedding-v3"
    embedding_dim: int = 1024

    # Agent 约束
    agent_max_steps: int = 8

    # 索引约束
    max_file_bytes: int = 300_000
    chunk_max_lines: int = 120
    embedding_batch_size: int = 10

    @property
    def sqlite_path(self) -> Path:
        return self.data_dir / "repomind.db"

    @property
    def resolved_database_url(self) -> str:
        if self.database_url:
            return self.database_url
        return f"sqlite:///{self.sqlite_path.as_posix()}"


settings = Settings()

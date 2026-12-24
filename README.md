# RepoMind · 代码仓库理解 Agent

给一个 Git 仓库，用自然语言问「这个功能是怎么跑通的」，得到带 `文件:行号` 证据、可点击跳转、且经过校验的回答。

> 从零实现的个人项目。设计文档见 [`docs/00-立项方案.md`](./docs/00-立项方案.md)。

## 当前进度

| 阶段 | 内容 | 状态 |
| --- | --- | --- |
| M0 | 脚手架、数据模型、健康检查、前端骨架 | 已完成 |
| M1 | 符号级索引 + 混合检索 | 待开始 |
| M2 | Agent 问答 + 引用校验 | 待开始 |
| M3 | 前端四页（问答 / 证据面板 / 概览 / 评测） | 待开始 |
| M4 | 评测集与消融对比 | 待开始 |

## 技术栈

- 后端：Python 3.12、FastAPI、SQLAlchemy 2、SQLite（FTS5 trigram）
- 前端：Vue 3 + TypeScript + Vite + Pinia + vue-router
- 模型（M1/M2 起）：DeepSeek（对话）、DashScope Embedding，均为 OpenAI 兼容接口，可用环境变量替换

## 快速开始

### 后端（API：<http://127.0.0.1:39820>）

```bash
cd backend
cp .env.example .env      # 可选，M0 不依赖任何 Key
uv sync
uv run uvicorn app.main:app --reload --host 127.0.0.1 --port 39820
```

- 健康检查：<http://127.0.0.1:39820/api/v1/health>
- 接口文档：<http://127.0.0.1:39820/docs>
- 测试：`uv run pytest -q`

### 前端（<http://localhost:39180>）

```bash
cd frontend
npm install
npm run dev
```

`/api` 已代理到后端 39820 端口，仓库页会显示后端连接状态。

## 目录结构

```
repomind/
├── backend/
│   ├── app/
│   │   ├── api/v1/          健康检查（M1 起：repos / chat / graph / eval）
│   │   ├── core/            配置（pydantic-settings）
│   │   └── db/              SQLAlchemy 模型 + FTS5 建表
│   ├── tests/
│   └── pyproject.toml
├── frontend/
│   └── src/
│       ├── views/           仓库 / 问答 / 概览 / 评测
│       ├── router/
│       └── api/
├── docs/
│   └── 00-立项方案.md
└── .gitignore
```

## 数据模型（M0）

`repos / files / symbols / edges / chunks / chunk_vecs / chunks_fts / conversations / messages / eval_runs / eval_items`

行号统一 1-based 闭区间；向量以 float32 小端字节串存 `chunk_vecs.vec`。

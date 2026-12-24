# RepoMind · 代码仓库理解 Agent

给一个 Git 仓库，用自然语言问「这个功能是怎么跑通的」，得到带 `文件:行号` 证据、可点击跳转、且经过校验的回答。

> 从零实现的个人项目，作者：徐自立（[@songruide](https://github.com/songruide)）。设计文档见 [`docs/00-立项方案.md`](./docs/00-立项方案.md)。

## 当前进度

| 阶段 | 内容 | 状态 |
| --- | --- | --- |
| M0 | 脚手架、数据模型、健康检查、前端骨架 | 已完成 |
| M1 | 符号级索引 + 混合检索（BM25 / 向量 / RRF） | 已完成 |
| M2 | Agent 问答 + 引用校验 + SSE 问答接口 | 已完成 |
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

### 命令行（M1：索引与检索）

```bash
cd backend
uv run python -m app.cli index D:/path/to/repo --name my-repo   # 建立符号级索引（本地路径或 Git URL）
uv run python -m app.cli repos                                  # 查看已索引仓库
uv run python -m app.cli search "用户登录校验" --repo 1 -k 8     # 默认 hybrid，无 Embedding Key 自动降级 BM25
uv run python -m app.cli search "split_until_fits" --repo 1 --strategy bm25 --path "backend/*" --lang python
uv run python -m app.cli ask "引用校验器是怎么核验引用的？" --repo 1 --show-trace   # Agent 问答（需 LLM_API_KEY）
```

- 向量检索需要 `backend/.env` 里的 `EMBEDDING_API_KEY`（默认 DashScope `text-embedding-v3`，任何 OpenAI 兼容 `/embeddings` 接口均可）；
- 未配置 Key 时 `hybrid` 自动降级为 BM25 并在结果里标注 `degraded: true`；
- 索引支持 `.py / .ts / .tsx / .js / .jsx / .vue / .md`，自动跳过 `.gitignore` 与常见构建目录。

### 接口（M1）

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| POST | `/api/v1/repos` | 创建仓库并后台索引（本地路径或 Git URL） |
| GET | `/api/v1/repos` / `/api/v1/repos/{id}` | 仓库列表 / 详情（含 stats） |
| GET | `/api/v1/repos/{id}/progress` | SSE 索引进度 |
| POST | `/api/v1/repos/{id}/search` | 检索：`query / k / strategy / path_glob / lang / kind` |
| POST | `/api/v1/repos/{id}/chat` | 问答（SSE）：`conversation / step / citation_check / answer / done` 事件，自动落库会话 |
| DELETE | `/api/v1/repos/{id}` | 删除仓库及其索引 |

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
│   │   ├── api/v1/          health、repos（创建/进度 SSE/检索）、chat（问答 SSE）
│   │   ├── agent/           6 个只读工具、决策循环、引用校验器、提示词
│   │   ├── core/            配置、LLM 客户端、Embedding 客户端
│   │   ├── db/              SQLAlchemy 模型 + FTS5 建表
│   │   ├── indexer/         walker / parser(tree-sitter) / chunker / pipeline
│   │   ├── store/           FTS 预分词与读写、向量存取与内存索引
│   │   ├── retrieval/       bm25 / vector / rrf / 统一入口
│   │   └── cli.py           index / repos / search / ask / delete
│   ├── tests/
│   └── pyproject.toml
├── frontend/
│   └── src/
│       ├── views/           仓库 / 问答 / 概览 / 评测
│       ├── router/
│       └── api/
├── docs/
│   ├── 00-立项方案.md
│   ├── 01-M1-索引与检索记录.md
│   └── 02-M2-Agent与引用校验记录.md
└── .gitignore
```

## 数据模型（M0）

`repos / files / symbols / edges / chunks / chunk_vecs / chunks_fts / conversations / messages / eval_runs / eval_items`

行号统一 1-based 闭区间；向量以 float32 小端字节串存 `chunk_vecs.vec`。

## 作者与许可

- 作者：徐自立（GitHub：[@songruide](https://github.com/songruide)）
- 许可：[MIT](./LICENSE)

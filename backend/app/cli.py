"""命令行入口：

    uv run python -m app.cli index <本地路径或 Git URL> [--name 名称]
    uv run python -m app.cli repos
    uv run python -m app.cli search "<查询>" --repo <id> [--strategy hybrid] [-k 8]
    uv run python -m app.cli ask "<问题>" --repo <id> [--show-trace]
    uv run python -m app.cli delete <id>
"""

from __future__ import annotations

import argparse
import json
import sys

from sqlalchemy import select

from app.agent.loop import AgentRunner
from app.core.llm import LLMError, get_llm_client
from app.db.base import SessionLocal, init_db
from app.db.models import Repo
from app.indexer.pipeline import index_repo
from app.indexer.source import SourceError, resolve_source
from app.retrieval.service import search_chunks
from app.store import fts as fts_store
from app.store import vectors as vector_store


def _ensure_utf8_stdout() -> None:
    try:
        sys.stdout.reconfigure(encoding="utf-8")
        sys.stderr.reconfigure(encoding="utf-8")
    except Exception:  # pragma: no cover
        pass


def cmd_index(args: argparse.Namespace) -> int:
    try:
        local_path, commit_sha = resolve_source(args.source)
    except SourceError as e:
        print(f"错误：{e}", file=sys.stderr)
        return 2

    init_db()
    with SessionLocal() as db:
        repo = db.execute(select(Repo).where(Repo.source == args.source)).scalars().first()
        name = args.name or local_path.name
        if repo is None:
            repo = Repo(name=name, source=args.source, commit_sha=commit_sha, status="pending", stats_json={})
            db.add(repo)
        else:
            repo.name = name
            repo.commit_sha = commit_sha
        db.commit()
        db.refresh(repo)

        def progress(p: dict) -> None:
            if not args.quiet:
                print(f"\r[索引] {p.get('files_done')}/{p.get('files_total')} 文件", end="", flush=True)

        try:
            stats = index_repo(db, repo, local_path, progress=progress)
        except Exception as e:  # noqa: BLE001
            print(f"\n索引失败：{e}", file=sys.stderr)
            return 1
        if not args.quiet:
            print()
        print(json.dumps({"repo_id": repo.id, "name": repo.name, "status": repo.status, "stats": stats}, ensure_ascii=False, indent=2))
    return 0


def cmd_repos(_args: argparse.Namespace) -> int:
    init_db()
    with SessionLocal() as db:
        rows = db.execute(select(Repo).order_by(Repo.id)).scalars().all()
        if not rows:
            print("（还没有仓库，先运行 index）")
            return 0
        for r in rows:
            stats = r.stats_json or {}
            print(
                f"#{r.id:<3} {r.name:<24} {r.status:<8} "
                f"文件 {stats.get('files_indexed', 0):<4} 符号 {stats.get('symbols', 0):<5} "
                f"chunk {stats.get('chunks', 0):<5} 向量 {stats.get('embeddings', 0):<5} | {r.source}"
            )
    return 0


def cmd_search(args: argparse.Namespace) -> int:
    init_db()
    with SessionLocal() as db:
        repo = db.get(Repo, args.repo)
        if repo is None:
            print(f"错误：仓库 #{args.repo} 不存在", file=sys.stderr)
            return 2
        if repo.status != "ready":
            print(f"错误：仓库 #{args.repo} 当前状态为 {repo.status}，尚未就绪", file=sys.stderr)
            return 2
        outcome = search_chunks(
            db,
            args.repo,
            args.query,
            k=args.k,
            strategy=args.strategy,
            path_glob=args.path,
            lang=args.lang,
            kind=args.kind,
        )
        if outcome.message:
            print(f"[提示] {outcome.message}")
        if not outcome.results:
            print("（没有命中）")
            return 0
        for i, h in enumerate(outcome.results, start=1):
            ranks = []
            if h.bm25_rank:
                ranks.append(f"bm25#{h.bm25_rank}")
            if h.vector_rank:
                ranks.append(f"vec#{h.vector_rank}")
            rank_text = f" [{', '.join(ranks)}]" if ranks else ""
            print(f"\n{i}. {h.path}:{h.start_line}-{h.end_line}  ({h.kind}{', ' + h.qualname if h.qualname else ''})  score={h.score:.4f}{rank_text}")
            snippet = h.text if len(h.text) <= 300 else h.text[:300] + "…"
            for line in snippet.splitlines()[:6]:
                print(f"   {line}")
    return 0


def cmd_ask(args: argparse.Namespace) -> int:
    init_db()
    with SessionLocal() as db:
        repo = db.get(Repo, args.repo)
        if repo is None:
            print(f"错误：仓库 #{args.repo} 不存在", file=sys.stderr)
            return 2
        if repo.status != "ready":
            print(f"错误：仓库 #{args.repo} 当前状态为 {repo.status}，尚未就绪", file=sys.stderr)
            return 2
        llm = get_llm_client()
        if not llm.configured:
            print("错误：未配置 LLM_API_KEY（backend/.env）", file=sys.stderr)
            return 2

        def emit(ev: dict) -> None:
            if ev.get("type") == "step" and args.show_trace:
                label = ev.get("action", "?")
                thought = ev.get("thought") or ""
                print(f"  · 步骤 {ev.get('step')} → {label} ({ev.get('latency_ms', 0)} ms) {thought}")

        runner = AgentRunner(db, repo, llm=llm, emit=emit)
        try:
            result = runner.run(args.question)
        except LLMError as e:
            print(f"\n错误：模型调用失败：{e}", file=sys.stderr)
            return 1
        except Exception as e:  # noqa: BLE001
            print(f"\n错误：{e}", file=sys.stderr)
            return 1

        print("\n" + result.answer + "\n")
        if result.citations:
            print("引用：")
            for c in result.citations:
                mark = "✓" if c["verified"] else "✗"
                extra = f" —— {c['reason']}" if c.get("reason") else ""
                print(f"  {mark} {c['path']}:{c['start_line']}-{c['end_line']}{extra}")
        if args.show_trace:
            print(f"\n共 {result.steps} 步，证据 {result.evidence_count} 条，修复 {result.repaired}，未验证引用 {result.unverified_count}")
            print("usage:", json.dumps(result.usage, ensure_ascii=False))
    return 0


def cmd_delete(args: argparse.Namespace) -> int:
    init_db()
    with SessionLocal() as db:
        repo = db.get(Repo, args.repo)
        if repo is None:
            print(f"错误：仓库 #{args.repo} 不存在", file=sys.stderr)
            return 2
        fts_store.delete_fts_for_repo(db, repo.id)
        vector_store.clear_cache(repo.id)
        db.delete(repo)
        db.commit()
        print(f"已删除仓库 #{args.repo}")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="repomind", description="RepoMind 命令行：索引仓库 / 检索代码")
    sub = parser.add_subparsers(dest="command", required=True)

    p_index = sub.add_parser("index", help="索引一个本地仓库或 Git URL")
    p_index.add_argument("source", help="本地路径或 Git URL")
    p_index.add_argument("--name", default=None, help="仓库显示名（默认取目录名）")
    p_index.add_argument("--quiet", action="store_true", help="不打印索引进度")
    p_index.set_defaults(func=cmd_index)

    p_repos = sub.add_parser("repos", help="列出已索引仓库")
    p_repos.set_defaults(func=cmd_repos)

    p_search = sub.add_parser("search", help="检索代码片段")
    p_search.add_argument("query", help="查询语句")
    p_search.add_argument("--repo", type=int, required=True, help="仓库 id")
    p_search.add_argument("--strategy", choices=["bm25", "vector", "hybrid"], default="hybrid")
    p_search.add_argument("-k", type=int, default=8)
    p_search.add_argument("--path", default=None, help="路径 glob，如 'backend/*'")
    p_search.add_argument("--lang", default=None, help="语言过滤：python/typescript/javascript/vue/markdown")
    p_search.add_argument("--kind", default=None, help="chunk 类型：symbol/module/window/doc")
    p_search.set_defaults(func=cmd_search)

    p_ask = sub.add_parser("ask", help="向仓库提问（Agent 检索 + 引用校验）")
    p_ask.add_argument("question", help="自然语言问题")
    p_ask.add_argument("--repo", type=int, required=True, help="仓库 id")
    p_ask.add_argument("--show-trace", action="store_true", help="打印 Agent 每一步调用的工具")
    p_ask.set_defaults(func=cmd_ask)

    p_delete = sub.add_parser("delete", help="删除仓库及其索引")
    p_delete.add_argument("repo", type=int)
    p_delete.set_defaults(func=cmd_delete)
    return parser


def main(argv: list[str] | None = None) -> int:
    _ensure_utf8_stdout()
    args = build_parser().parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())

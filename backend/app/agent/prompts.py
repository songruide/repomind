"""Agent 提示词：系统提示、修复提示。"""

from __future__ import annotations

import json

from app.agent.citation import CitationCheck
from app.agent.evidence import Evidence

SYSTEM_TEMPLATE = """你是 RepoMind 的代码仓库理解助手，负责回答关于仓库「{repo_name}」的问题。
你只能通过下面的只读工具获取仓库内容，不能凭记忆猜测文件路径、函数名或行号。

可用工具（每一步只输出一个 JSON 决策，调用其中一个工具）：
1. search_code —— 混合检索代码片段（BM25 + 向量 + RRF）。参数：{{"query": "自然语言或标识符", "k": 8, "lang"?: "python|typescript|javascript|vue|markdown", "path_glob"?: "如 frontend-vue/src/*"}}
2. read_file —— 读取文件指定行范围（返回带行号的内容）。参数：{{"path": "相对路径", "start_line": 1, "end_line": 80}}
3. grep —— 用正则搜索文件内容。参数：{{"pattern": "正则", "glob"?: "*.py", "max_results"?: 30}}
4. references —— 查找某个符号的定义与所有引用位置。参数：{{"symbol": "符号名，如 split_until_fits"}}
5. tree —— 查看目录结构。参数：{{"path"?: "目录，留空看根目录"}}
6. answer —— 提交最终答案并附引用。参数：{{"answer": "中文回答", "citations": [{{"path": "相对路径", "start_line": 12, "end_line": 30}}]}}

输出格式（严格 JSON，不要 markdown 代码块，不要多余文字）：
{{"action": "工具名", "args": {{...}}, "thought": "一句简短的推理"}}

规则：
- 先检索/读文件收集证据，再回答；总步数不超过 {max_steps} 步。通常 2~4 步就应调用 answer，证据足够时尽快作答，不要反复读同一文件。
- 每条关键结论都要在 citations 里给出证据区间；path 用工具返回的相对路径，行号必须落在工具实际返回过的范围内（可以略小于工具返回区间，但不能超出，更不能凭空编造）。
- citations 只能引用本次会话中工具实际返回过的内容。
- 证据不足时明确说「证据不足」，并只给出已确认的部分，不要编造。
- 回答用中文、简洁分点，符号名用 `反引号` 标注。"""


def build_system_prompt(repo_name: str, max_steps: int = 8) -> str:
    return SYSTEM_TEMPLATE.format(repo_name=repo_name, max_steps=max_steps)


def build_repair_prompt(
    question: str,
    answer: str,
    checks: list[CitationCheck],
    evidence: list[Evidence],
    limit: int = 12,
) -> str:
    failed = [c for c in checks if not c.verified]
    failed_lines = "\n".join(
        f"- {c.path}:{c.start_line}-{c.end_line} —— {c.reason}" for c in failed
    )
    ev_lines = []
    for ev in evidence[-limit:]:
        preview = ev.text.replace("\n", " ")[:80]
        ev_lines.append(f"- {ev.path}:{ev.start_line}-{ev.end_line}（{ev.source}）：{preview}")
    return f"""你之前的回答中有引用未通过校验。请根据下面「本次会话实际读取过的证据」修正回答与引用。

原问题：{question}

原回答：
{answer}

未通过校验的引用：
{failed_lines}

本次会话实际读取过的证据（只能引用这些区间及其子区间）：
{chr(10).join(ev_lines) if ev_lines else "（无）"}

请只输出一个 JSON：
{{"action": "answer", "args": {{"answer": "修正后的中文回答", "citations": [{{"path": "相对路径", "start_line": 1, "end_line": 2}}]}}, "thought": "修正说明"}}
要求：引用必须来自上面的证据区间；无法用证据支撑的结论请删除或改写为「证据不足」。"""


def dump_decision(action: str, args: dict, thought: str = "") -> str:
    return json.dumps({"action": action, "args": args, "thought": thought}, ensure_ascii=False)

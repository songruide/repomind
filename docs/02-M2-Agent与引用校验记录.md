# M2 记录：Agent 问答 + 引用校验

> 2026-12-24

## 做了什么

| 模块 | 文件 | 说明 |
| --- | --- | --- |
| LLM 客户端 | `app/core/llm.py` | OpenAI 兼容 `/chat/completions`，`response_format=json_object`，端点不支持时自动去掉重试；返回 content / usage / latency |
| 6 个只读工具 | `app/agent/tools.py` | `search_code`（hybrid 检索）、`read_file`（带行号、路径越界防护、200 行上限）、`grep`（正则 + glob）、`references`（符号定义 + 词边界引用扫描）、`tree`、`answer`；每个工具返回文本 + `Evidence` |
| 引用校验器 | `app/agent/citation.py` | 合并结构化 citations 与正文 `[path:start-end]`；硬规则：文件在索引中、行号在文件范围内、区间与本次会话实际读过的 Evidence 有重叠；软检查：反引号标识符是否出现在证据文本 |
| Agent 循环 | `app/agent/loop.py` | JSON 决策 → 执行工具 → 回填观测（单条 ≤1800 字，总长超 12000 字从最旧观测压缩）→ 最多 8 步 → 步数用尽强制作答；引用不通过时带失败原因与已读证据修复一次；仍失败标 `unverified` 并在答案末尾加提示 |
| SSE 问答 | `app/api/v1/chat.py` | 后台线程跑 Agent + `queue.Queue` 推事件：`conversation / step / citation_check / answer / done`；会话与消息（含 citations/trace/usage）落库 |
| CLI | `app/cli.py` | 新增 `ask "<问题>" --repo <id> [--show-trace]` |

## 关键决策

1. **不用函数调用（function calling）而用 JSON 决策**：兼容任何 OpenAI 兼容端点；解析器兼容代码块围栏、前后缀文字、参数平铺在顶层（如 `{"action":"answer","answer":"..."}`）以及 `answer/text/content` 字段别名。
2. **引用校验的证据只认本次会话工具返回过的内容**：不是重新读磁盘，而是对比 `Evidence` 注册表——模型没读过的区间一律不通过，这是防幻觉的核心。
3. **修复只做一次**：修复提示里给出失败引用 + 原因 + 已读证据清单，要求模型在证据范围内重答；仍不过就如实标注 `unverified`，不在答案里假装通过。
4. **SSE 用「工作线程 + 队列」**：Agent 是同步代码（httpx + SQLAlchemy 同步会话），放进后台线程跑，主线程从队列取事件逐条 `yield`，步骤事件实时到达，结束后统一落库。

## 验收结果

- 单测：27 passed（新增 `test_citation.py` 6 项、`test_tools.py` 2 项、`test_agent.py` 6 项、`test_chat_api.py` 1 项；覆盖正常问答、引用修复成功、修复失败标注、步数用尽强制作答、非法 JSON 恢复、SSE 事件与落库、会话续聊）。
- 真实 Embedding：从 `D:/aippt_vue/backend/.env` 读取的兼容端点同时支持 `text-embedding-v3`（1024 维）。真实向量索引完成：`repomind` 267 chunks、`aippt-vue` 2375 chunks 全部带向量；真实 hybrid 检索命中示例：`docs/00-立项方案.md:132-141`（bm25#2 + vec#1，RRF 0.0325）。
- 真实 Agent 运行（DeepSeek via 兼容端点）：
  - 第 1 次：6 步工具调用后在第 7 步给出 answer，但暴露模型把 `answer` 平铺在顶层导致解析为空 → 修复 `parse_decision` 并补提示词「证据足够时尽快 answer」；
  - 第 2 次：6 步（search_code ×2 → grep → read_file ×3）→ 给出结构完整的回答 → 校验器把 9 条引用全部标为「文件不在索引中」（当时索引是 M1 时建的，还没有 `app/agent/`）→ 触发一次修复 → 仍不通过 → 答案末尾追加未通过提示。这次运行验证了校验器与修复链路在真实模型输出上按预期工作（索引过期时确实会拦）；
  - 重新索引后再次调用，模型服务返回 `400 overdue-payment`（阿里云百炼账号欠费/额度用尽），LLM 与 Embedding 调用均被拒；CLI 已改为友好报错而非抛栈。
- 待补：账号恢复后补一次「真实 LLM + 校验全部通过」的完整运行记录；当前最终答案按事件整条推送，逐 token 流式留到 M3 前端联调时评估。

## 已知限制

- 只读工具，不改代码；`references` 基于词边界扫描，跨文件重名符号可能多报（已按定义文件优先展示）；
- `grep` / `references` 每次扫描磁盘，未做缓存；大仓库（数千文件）下可能偏慢，M4 再评估；
- 真实 LLM 的可控性（步数、是否过早作答）依赖提示词，后续用评测集量化。

<p align="center">
  <img src="docs/assets/hero.svg" alt="Guildhouse — 长期 Agent 有官署，每次委派有回执" width="100%">
</p>

<p align="center">
  <a href="https://github.com/kabishou11/guildhouse/actions/workflows/ci.yml"><img src="https://github.com/kabishou11/guildhouse/actions/workflows/ci.yml/badge.svg" alt="CI"></a>
  <a href="LICENSE"><img src="https://img.shields.io/badge/license-MITNC--1.0-red.svg" alt="License: MITNC-1.0"></a>
  <a href="pyproject.toml"><img src="https://img.shields.io/badge/python-3.11%2B-2b5a86.svg" alt="Python 3.11+"></a>
  <a href="docs/mcp.md"><img src="https://img.shields.io/badge/MCP-stdio-d5472a.svg" alt="MCP stdio"></a>
</p>

# Guildhouse

> **长期 Agent 有官署，每次委派有回执。**
> *Long-lived agents. Bounded delegation. Receipts for everything.*

**简体中文** · [English](README.md)

Guildhouse 是一个公开的、自托管的 **长期 AI Agent 团队运行时**（MITNC-1.0：对除 Anthropic 之外的所有人采用 MIT 式条款）。每个 Agent 拥有持久身份和一份不可变、带版本的
**宪章（Charter）**。需要时，Agent 用 `delegate(role, brief)` 把一项有边界的只读子任务交给队友：子任务在**全新上下文**里
运行，可与兄弟任务**并行**、共享同一棵任务树的**硬预算**，并且工具与路径范围只能比父任务更窄。读取敏感文件要等人类盖章。
每次模型调用先预留、后结算；每个动作都写进哈希链审计日志。

**CodexLoom 把一条条 Thread 织成了组织；Guildhouse 给这个组织装上了受治理的运行时。**

[60 秒上手](#60-秒上手) · [为什么是 Guildhouse](#为什么是-guildhouse) · [`guild prove`：12 条不变量](#guild-prove12-条不变量不是口头承诺) · [架构](docs/architecture.md) · [安全模型](docs/security.md) · [委派协议](docs/delegation.md) · [团队与 Topic](docs/team-and-topics.md) · [自动化](docs/automations.md) · [渠道](docs/channels.md) · [CLI](docs/cli.md) · [MCP](docs/mcp.md)

<p align="center">
  <img src="docs/assets/screenshot-overview.png" alt="Guildhouse 总览：委派图、实时运行列表与一条等待盖章的敏感文件审批" width="100%">
</p>

---

## 60 秒上手

### 方式 A：从 Release 安装 wheel，零钥匙跑 demo

```sh
pip install https://github.com/kabishou11/guildhouse/releases/download/v0.1.0/guildhouse-0.1.0-py3-none-any.whl
guild demo
```

### 方式 B：从源码运行

需要 macOS 或 Linux（POSIX 环境）、[uv](https://docs.astral.sh/uv/)、Node 24+ 与 npm。

```sh
git clone https://github.com/kabishou11/guildhouse.git
cd guildhouse
make install        # uv sync --extra dev --extra mcp  +  npm ci
make web            # 把 WebUI 构建进 src/guildhouse/static
uv run guild demo
```

### 方式 C：Docker

```sh
docker compose up --build -d
docker compose exec guildhouse guild token   # 复制 owner token
# 打开 http://127.0.0.1:8787
```

`guild demo` **不需要任何 API Key**。它会生成一个小工作区、三个由确定性离线 `mock` provider 驱动的宪章 Agent，并立刻开跑：

1. `chief`（Review Lead）**并行**委派给 `scout` 与 `auditor`——每个子 Agent 只看到自己的 brief。
2. `auditor` 走到 `secrets/prod.env`，干净地挂起，等你**批准**。
3. 在收件箱点击批准（或 `guild --data ~/.guildhouse/demo approvals approve <id>`），同一个 run 从 checkpoint 续跑。
4. `chief` 发布受管产物 `review.md`。时间线里能看到引擎采集的证据、任务树预算，以及从"投毒" runbook 里扫出的 3 条注入标记——被标记、转义、忽略，但从未被执行，也从未被悄悄丢弃。

demo 服务器运行时，可以在另一个终端体验 CLI（demo 数据目录是 `~/.guildhouse/demo`）：

```sh
guild --data ~/.guildhouse/demo approvals ls
guild --data ~/.guildhouse/demo run ls
guild --data ~/.guildhouse/demo search retry
guild --data ~/.guildhouse/demo audit verify
guild --data ~/.guildhouse/demo prove     # 12 条不变量，离线约 2 秒
```

---

## 为什么是 Guildhouse

[CodexLoom](https://github.com/yan5xu/codexloom) 是同赛道最有灵气的项目：它让长期存活的 Codex thread 像一个组织。
Guildhouse 回答的是下一个问题：**这个组织能不能做可问责的工作？** 下面每一条 CodexLoom 事实都钉在
[`332d4a8`](https://github.com/yan5xu/codexloom/commit/332d4a853719285aa5cfd8120c35fa804add4254)（2026-08-20，写作时 394★）这个 commit 上，并附公开链接。

| | CodexLoom @ `332d4a8` | Guildhouse v0.1 |
|---|---|---|
| **许可** | Elastic License 2.0——source-available，禁止托管服务化（[LICENSE](https://github.com/yan5xu/codexloom/blob/332d4a853719285aa5cfd8120c35fa804add4254/LICENSE)） | **MITNC-1.0**（MIT + NO CLAUDE）：对除 **Anthropic, PBC 及其关联方** 之外的所有人采用 MIT 式条款（[LICENSE](LICENSE)，SPDX `LicenseRef-MITNC-1.0`） |
| **运行时** | 构建在 Codex 上：包一个共享的 `codex app-server`（[README](https://github.com/yan5xu/codexloom/blob/332d4a853719285aa5cfd8120c35fa804add4254/README.md)、[handbook](https://github.com/yan5xu/codexloom/blob/332d4a853719285aa5cfd8120c35fa804add4254/docs/handbook.md)） | **自带受治理 loop**，不锁 Codex CLI |
| **模型** | 跟着 Codex 走 | OpenAI-compatible（LiteLLM、vLLM、Ollama、DeepSeek、Qwen、OpenRouter…）、Anthropic Messages、离线 `mock` |
| **任务内委派** | Agent 间靠持久消息与 Topic 异步协作；没有"带着新上下文跑完再把结果交回调用者"的任务级子 run | **`delegate(role, brief)`**：fresh context、并行 fan-out + all-settled join、深度/并发/派发上限、工具与 scope 只收紧、共享树预算、引擎自动采集证据 |
| **默认姿态** | 它自己的审计写明：新 Agent 默认 `danger-full-access` + 审批策略 `never`（[audit F-01](https://github.com/yan5xu/codexloom/blob/332d4a853719285aa5cfd8120c35fa804add4254/docs/technical-debt-audit.md)） | **只有只读工具**——无 shell、无网络、不可写仓库；敏感读取必须审批；产物按 id 下载 |
| **控制面鉴权** | 它自己的审计写明：控制面未鉴权、信任 loopback、通配 CORS，F-01 被标为 *Deferred* | **所有 API 都要 Bearer token**；默认只绑 `127.0.0.1`；同源校验；无通配 CORS；非回环绑定需显式开关 |
| **持久化** | JSON/NDJSON 文件账本（[handbook](https://github.com/yan5xu/codexloom/blob/332d4a853719285aa5cfd8120c35fa804add4254/docs/handbook.md)） | **SQLite WAL**：短事务单写者、attempt 围栏、可恢复 checkpoint、事件序号无缺口 |
| **崩溃语义** | 该 commit 文档未把这一点纳入持久化模型 | 崩溃时在途模型调用记为 `outcome_unknown`：保守计入预留费用，**绝不静默重派**；已提交的工具/子 run/产物步骤永不重复 |
| **历史搜索** | 仍是 backlog（[issue #91](https://github.com/yan5xu/codexloom/issues/91)） | **FTS5 trigram + LIKE 兜底**，2 字中文也能搜；带片段、Agent 与类型过滤 |
| **回执** | 它的审计记录了尚未关闭的恢复/CI 缺口（F-10 partial、F-16 open） | **哈希链审计日志**（`guild audit verify`）、用量账本、任务树硬预算、**`guild prove`** 12 条不变量 |

**CodexLoom 仍然领先的地方（说实话）：** 外部渠道（飞书 / Slack / Parall）、Schedule、持久 Trigger、Topic、Codex
Desktop/Mobile 多端续接、更成熟的 UI 与真实社区。这些都在我们的[路线图](#路线图与-v01-刻意不做的事)里。CodexLoom
率先证明了这个品类，值得尊重。

> Guildhouse 是独立项目，**没有复制** CodexLoom 的任何代码或文案（它用 ELv2，我们用 MITNC-1.0）。上表每条 CodexLoom
> 陈述都给了公开 permalink，可自行核验；完整引用与分析见 [docs/comparison.md](docs/comparison.md)。

---

## `guild prove`：12 条不变量，不是口头承诺

谁都会在 README 里写"安全""持久"。Guildhouse 把检查也一起发布了：

```sh
$ uv run guild prove
✓ happy_path_isolation     3-run tree completed; 1 artifact; children saw only their briefs
✓ parallel_fanout          both children reached the async barrier concurrently
✓ path_jail                3 escapes denied, sensitive search skipped, valid read kept
✓ approval_gate            suspend → approve → resume; deny yields honest error; double decision rejected
✓ scope_depth_inheritance  tools/scope narrowed, depth-2 child lost delegate, depth-3 blocked
✓ budget_hard_stop         stopped after 2 calls at $1.0640 of $2.00; ledger reconciled
✓ crash_recovery           mid-call crash → outcome_unknown (no retry); post-commit crash → resumes with 1 artifact, 2 calls
✓ cancel_cascade           3-run tree cancelled; approval expired; no calls after cancel; reservations cleared
✓ untrusted_envelope       envelope escaped and nonce-tagged; 4+ injection flags recorded without dropping evidence
✓ audit_chain_and_seq      8 events gap-free; chain of 9 entries verified; tamper detected at seq 1
✓ search_cjk_english       trigram found 4-char CJK, LIKE fallback found 2-char CJK, English + filters work
✓ api_auth_and_artifacts   401/403 enforced, no wildcard CORS, artifact served as attachment, no path leak, remote bind gated
12/12 invariants hold
```

每个场景都会起一个一次性临时实例，用脚本化 mock Agent 走真实的 SQLite / HTTP / 运行时代码，端到端验证一条性质。
`--json` 可直接进 CI。原始输出见 [docs/evidence/prove.txt](docs/evidence/prove.txt)。另有 75 个 pytest 用例覆盖单元逻辑、
模型适配器、故障注入、真实服务器 SSE、CLI 与 MCP。两轮对抗式代码审查共发现 25 项问题，其中 24 项已修复并有回归测试，1 项为已文档化的平台限制（仅 POSIX），见 [docs/CODE_REVIEW.md](docs/CODE_REVIEW.md)。

---

## 90 秒看懂模型

| 概念 | 含义 |
|---|---|
| **Agent 与宪章** | 持久身份（`name`、`title`）+ 不可变、带版本的**宪章**：identity、domain、scope、standing instructions、model、tools、可委派角色、可发消息对象、预算默认值。修订会产生 `v2`、`v3`…；已在跑的 run 留在启动时的版本。 |
| **派活与 run** | 派活会创建一个带**树预算**的 session、一个根 run 和一条持久消息。同一个 Agent 一次只处理一个根任务，其余排队且不丢。 |
| **`delegate(role, brief)`** | 唯一能创建子 run 的工具。子 run 的上下文里**只有** brief；工具是父 run 的子集，路径范围只能更窄，预算共享同一棵树。一次回复里的多个 delegate 并行扇出，全部落定（all-settled）后父 run 才继续。 |
| **Brief** | 严格 schema、≤ 8 KB：`goal`（8–4000 字符）、`scope {will_touch, read_only: true, paths ⊆ 父}`、`output {evidence_required: true}`、`boundaries`（1–10 条）、可选 `deadline_ms`。由引擎硬校验。 |
| **证据（Evidence）** | 由**引擎**从该 run 真实成功的 `read_file` / `search_text` 调用里采集，**不采信模型自报**。brief 要求证据却一条没有时，报告会被标 `evidence_missing`。 |
| **审批（Approval）** | 读取敏感路径（`.env*`、`*.pem`、`*.key`、`secrets/`…）会生成一次性、持久化的审批，key = run + tool_call + 参数哈希。run 在 checkpoint 挂起并释放协程；批准后续跑。已取消的 run 不能被旧审批复活。 |
| **不可信信封（Untrusted envelope）** | 所有工具输出与子报告都包在带 nonce 的 `<untrusted>` 信封里；内容里的闭合标签会被转义，指令形模式会被标记。**只标记、转义，不丢弃**——审代码本来就会引用可疑字符串。 |
| **产物（Artifacts）** | Agent 用 `write_artifact` 把交付物写进受管存储（SHA-256，按 id 下载），永远不改仓库。 |
| **回执（Receipts）** | 只追加的哈希链 `audit_log`（SQLite 触发器拒绝 UPDATE/DELETE）；每会话无缺口事件流；按模型调用记账的 usage ledger；`guild audit verify` 从创世条目重算整条链。 |
| **团队与 Topic** | 汇报线（每人最多一个上级、禁环）与协作组是显式的治理记录。**Topic** 是有完成边界的持久协调记录：唯一负责 Agent、参与者、带版本的 brief（summary / facts / next / limitations）、`waiting_on`、`result_ready`、证据链接与连续的因果活动日志。Agent 通过 `topic_update` 更新（负责 Agent 可改 brief/waiting/result；参与者只能加 note）。详见 [docs/team-and-topics.md](docs/team-and-topics.md)。 |
| **自动化（Automations）** | **Schedule**（cron + 时区）每个时段只产生一条幂等 occurrence 消息（`schedule:<id>:<scheduled_at>`），错过只合并补一次、崩溃不重复；**Trigger** 支持 HMAC-SHA256 签名 Webhook（条件匹配、delivery id 去重、one-shot）与轮询 GitHub PR / Workflow Run，首次轮询只记基线、不为存量事件开跑。详见 [docs/automations.md](docs/automations.md)。 |
| **渠道（Channels）** | 受治理的外部会话：Connection（mock / Slack / 飞书 / 签名 Webhook 桥）→ 会话**候选** → **Membership**（Agent、purpose、role、guidance、触发/回复/外发策略、trust domain；新建默认暂停）→ Inbox → 正常根 run → Outbox。外部正文以不可信信封进入；只有最终答复会被投递（默认 reply-only，proactive 需显式授权）；Outbox 带租约、3 次退避重试与手动重试。详见 [docs/channels.md](docs/channels.md)。 |

### 执行与崩溃语义

```
queued → running → { waiting_approval | waiting_children } → queued → … → completed | partial | failed | cancelled
```

- **单写者、短事务。** 每次状态变更都与它对应的事件在同一事务提交；事务绝不跨模型或工具调用。
- **挂起即数据。** 遇到审批或委派子任务时，run 写 checkpoint、落状态、结束执行协程。reconciler 只是对已提交状态做查询：决定到达或子 run 全部终态后再把它放回队列。
- **Attempt 围栏。** 领取 run 时 `attempt + 1`，之后所有写入都带 `AND attempt = ?`，迟到或过期的任务无法覆盖新状态。
- **调用中途崩溃 = `outcome_unknown`。** 请求与最坏情况预留在派发**之前**提交；如果响应提交前进程死亡，下次启动会把预留保守计费、把调用标为 `outcome_unknown`、诚实地结束该 run——不会静默重复扣费。已提交的工具结果、子 run、审批和产物按 `(run, tool_call)` 幂等，绝不重复执行。
- **预算。** 每棵树只有一个 `cap_usd`。模型调用前原子预留最坏成本（估算输入 + max_output），响应后按实际 usage 结算；实测超过预留就拉起 `stop_flag` 停掉整棵树；80% 发一次告警。子 run 共享根预算。
- **取消**单调且级联整棵子树：待审批变 `cancelled`，在途任务被取消，在途调用的预留被保守结算，之后不会再有任何模型调用。

更详细的时序图与表结构见 [docs/architecture.md](docs/architecture.md)。

<p align="center">
  <img src="docs/assets/screenshot-run.png" alt="Guildhouse run 档案页：委派树、实时时间线、预算账本、证据与 review.md 产物" width="100%">
</p>

---

## 工具与安全姿态

| 工具 | 能做什么 | 边界 |
|---|---|---|
| `list_files` | 列出 scope 内文件 | 每次 ≤ 200 条；跳过符号链接目录与忽略目录 |
| `read_file` | 带行号读 UTF-8 文本 | ≤ 400 行 / 256 KB；逐级 `O_NOFOLLOW` 走路径；**敏感路径需审批** |
| `search_text` | 字面量或正则搜索 | ≤ 50 命中；跳过二进制/大文件；**完全跳过敏感文件** |
| `write_artifact` | 把交付物写进产物库 | 简单文件名、≤ 256 KB、不碰仓库、按 tool_call 幂等 |
| `delegate` | 派生有边界的子 run | 角色白名单、深度 ≤ 2、派发/并发上限、scope ⊆ 父、tools ⊆ 父 |
| `send_message` | 给队友排一条持久异步消息 | 收件人白名单；立即返回 |

**v0.1 没有 shell 工具、没有网络工具、没有仓库写工具、没有通用的 MCP 工具桥。** Agent 能干的事就是上面这些。

- **本地优先的控制面。** 默认 `127.0.0.1:8787`。除 `/api/v1/health` 外所有 API 都要 `Authorization: Bearer <token>`（自动生成、`0600` 权限、常量时间比较、失败限速）。没有通配 CORS；带外站 `Origin` 的写请求直接 `403`。非回环绑定必须显式设置 `GUILDHOUSE_ALLOW_REMOTE=1`。
- **浏览器侧卫生。** 严格 CSP、`X-Frame-Options: DENY`、`nosniff`；模型输出不做 raw HTML 渲染；产物只能按 id 取，`/raw` 一律 `Content-Disposition: attachment`。
- **提示注入是"被圈住"，不是"被消灭"。** 只读工具意味着最坏情况是报告写坏，而不是 `rm -rf`；再加上不可信信封、标记与敏感读取的人工审批。残余风险写在 [docs/security.md](docs/security.md)。

---

## Provider 与预算

`mock/*` 零配置。真实 Provider 写在 `<data>/guildhouse.toml`，**密钥只从环境变量读取**，不进 DB、不进 UI。
真实模型还必须显式配置价格——没有价格的模型无法执行预算，Guildhouse 直接拒绝调用。

```toml
[providers.openai]                 # OpenAI-compatible：LiteLLM、vLLM、Ollama、DeepSeek、Qwen、OpenRouter……
type = "openai"
base_url = "http://127.0.0.1:4000/v1"   # 例如 LiteLLM 代理 → 任意模型
api_key_env = "OPENAI_API_KEY"

[providers.anthropic]
type = "anthropic"
base_url = "https://api.anthropic.com"
api_key_env = "ANTHROPIC_API_KEY"

[pricing."openai/gpt-4.1-mini"]
input_per_mtok = 0.40
output_per_mtok = 1.60
# cache_read_per_mtok = 0.10

[pricing."anthropic/claude-sonnet-4-5"]
input_per_mtok = 3.00
output_per_mtok = 15.00
```

然后把宪章的 `model` 改成 `openai/gpt-4.1-mini` 或 `anthropic/claude-sonnet-4-5`。v0.1 适配器是
非流式请求/响应；调用失败或未定价会以 `provider_error` 结束 run（不盲目重试）。预算预留使用保守 token 估算，
实测超预留会拉起停树标志。详见 [docs/providers.md](docs/providers.md)。

---

## CLI、HTTP API 与 MCP

```text
guild init | serve | demo | prove | mcp | token | status
guild agent ls | show NAME | new NAME … | pause NAME | resume NAME
guild assign AGENT "目标" [--budget 0.5] [--wait]
guild run ls | show RUN_ID | cancel RUN_ID
guild approvals ls | approve ID [--reason …] | deny ID [--reason …]
guild msg send AGENT "内容" [--subject …] | msg ls AGENT
guild search "查询" [--agent NAME] [--kind report|message|artifact]
guild usage [--group-by agent|model|day]
guild audit verify | ls | export [--out audit.ndjson]
```

本地生命周期命令（`init`、`serve`、`demo`、`prove`、`token`、`mcp`）离线可用；控制命令通过 HTTP 访问运行中的服务器，
token 取自 `<data>/token`。全局参数 `--data`、`--url`、`--json` 放在子命令之前，例如
`guild --data ~/.guildhouse/demo --json run ls`。完整参考：[docs/cli.md](docs/cli.md)。

REST API 位于 `/api/v1`（agents、charters、assignments、messages、runs、approvals、artifacts、search、usage、audit、
org、config），另有 `GET /api/v1/sessions/{id}/stream?after_seq=N` 提供 SSE：先从游标重放已提交事件，再持续跟随；
断线用 `Last-Event-ID` 或 `after_seq` 重连，不漏不重。

**MCP（stdio）。** Claude Code、Codex、Cursor 等任何 MCP 客户端都能把这间"官署"当成一支长期 Agent 团队来用。
安装可选依赖（`pip install 'guildhouse[mcp]'` 或 `uv sync --extra mcp`），保持 `guild serve`/`guild demo` 运行，
然后注册：

```json
{
  "mcpServers": {
    "guildhouse": {
      "command": "guild",
      "args": ["--data", "/Users/you/.guildhouse", "mcp"],
      "env": { "GUILDHOUSE_URL": "http://127.0.0.1:8787" }
    }
  }
}
```

demo 数据目录用 `~/.guildhouse/demo`。暴露的工具：`guildhouse_list_agents`、`guildhouse_assign`（默认异步，可等待）、
`guildhouse_get_run`、`guildhouse_search`、`guildhouse_list_approvals`。**审批刻意不作为 MCP 工具暴露**——模型不能
自己批准自己的敏感文件访问。详见 [docs/mcp.md](docs/mcp.md)。

---

## 更多截图

| | |
|---|---|
| ![Agent 档案](docs/assets/screenshot-agent.png) **Agent 档案**——宪章、委派策略、预算、持久消息与派活框 | ![Ledger](docs/assets/screenshot-ledger.png) **Ledger**——按 Agent 的用量、每日消耗、哈希链审计浏览器 |
| ![搜索](docs/assets/screenshot-search.png) **搜索**——跨报告、消息、产物的 FTS5 片段 | ![产物](docs/assets/screenshot-artifact.png) **产物预览**——demo run 产出的 `review.md` |

---

## 路线图与 v0.1 刻意不做的事

**v0.1 刻意不做**（先把内核做得无聊地可靠）：外部渠道（飞书 / Slack / Telegram）、工作区写工具或沙箱执行、
网络外发工具、多租户鉴权或多节点 worker、向量/语义记忆、Provider 流式输出、供 Claude Code 直连的
Anthropic `/v1/messages` 入站网关、导入 Codex/Claude thread 历史，以及正式上 PyPI。（Topic、汇报线、协作组、Schedule、Webhook/GitHub Trigger，以及 mock / Slack / 飞书 / 签名 Webhook 桥渠道已落地 `main`。）

**接下来大致按此顺序：**
1. Provider 流式输出与 token 级时间线；更完整的 Anthropic 兼容入站，方便编码 CLI 直连。
2. 可选开启的沙箱写工具（`worktree` 隔离、命令白名单）与带 SSRF 防护的外发白名单。
3. 运维打磨：备份恢复演练、事件保留/压缩、OTel GenAI span、Helm chart、正式上 PyPI。

## 贡献、安全与许可

- **贡献：** 见 [CONTRIBUTING.md](CONTRIBUTING.md)。`make install && make web` 后跑 `make test`、`make lint`、`uv run guild prove`。
- **安全：** 漏洞请通过 GitHub Security Advisories 私下报告，见 [SECURITY.md](SECURITY.md)；威胁模型见 [docs/security.md](docs/security.md)。
- **许可：** [MITNC-1.0](LICENSE)（MIT + NO CLAUDE，SPDX `LicenseRef-MITNC-1.0`）。对除 Anthropic, PBC 及其关联方之外的所有人授予 MIT 式权利；独立开发者与公司可自托管、内嵌、修改，也可作为托管服务提供。具体排除与传导条款以 `LICENSE` 原文为准。2026-12-21 之前发布的 v0.1.0 产物仍为 Apache-2.0；`main` 及后续版本为 MITNC-1.0。
- **文档：** [架构](docs/architecture.md) · [对比](docs/comparison.md) · [安全](docs/security.md) · [委派](docs/delegation.md) · [团队与 Topic](docs/team-and-topics.md) · [自动化](docs/automations.md) · [渠道](docs/channels.md) · [Provider](docs/providers.md) · [CLI](docs/cli.md) · [MCP](docs/mcp.md) · [代码审查](docs/CODE_REVIEW.md) · [更新日志](CHANGELOG.md)

<p align="center"><sub>Guildhouse v0.1.0 — 长期 Agent 有官署，每次委派有回执。</sub></p>

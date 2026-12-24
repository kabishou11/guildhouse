# Guildhouse launch kit

Everything needed to show Guildhouse v0.2.0 to the right people without spamming anyone. Focus is the **core
features**: governed delegation, hard budgets, approvals, crash-safe receipts — plus the v0.2 office surface
(Teams & Topics, Automations, Channels) and the MITNC-1.0 license.

**Canonical links**

| What | URL |
|---|---|
| Source | https://github.com/kabishou11/guildhouse |
| Landing page | https://www.kabishou.com/guildhouse/ |
| v0.2.0 release (wheel + sdist) | https://github.com/kabishou11/guildhouse/releases/tag/v0.2.0 |
| Proof output | https://github.com/kabishou11/guildhouse/blob/main/docs/evidence/prove.txt |
| Comparison (pinned to CodexLoom `332d4a8`) | https://github.com/kabishou11/guildhouse/blob/main/docs/comparison.md |
| Code review (25 findings) | https://github.com/kabishou11/guildhouse/blob/main/docs/CODE_REVIEW.md |
| License | https://github.com/kabishou11/guildhouse/blob/main/LICENSE |

**One-liners**

- EN: *A self-hosted governed runtime for long-lived AI agent teams: versioned charters, fresh-context bounded
  delegation, hard budgets, human approvals, crash-safe receipts — 18 deterministic proofs, MITNC-1.0.*
- CN: *自托管的长期 AI Agent 团队受治理运行时：版本化宪章、全新上下文的有界委派、硬预算、人工审批、崩溃可证回执；18 条确定性不变量，MITNC-1.0。*

**Rules of engagement**

- Disclose affiliation: “I built Guildhouse …”.
- Only post where the topic genuinely matches (multi-agent orchestration, agent budgets, approvals, self-hosted
  agents, MITNC adoption). One thoughtful post beats ten link-drops.
- No vote manipulation, no automated blasts, no identical text across communities. Follow each community's
  self-promotion rules; some require flair or a participation history.

---

## 1. Hacker News — Show HN

- **Title:** `Show HN: Guildhouse – self-hosted governed runtime for AI agent teams`
- **URL:** https://github.com/kabishou11/guildhouse
- **First comment (post immediately after submitting):**

> Hi HN — I built Guildhouse because “multi-agent” demos felt easy and accountable agent work felt hard.
>
> What it does: long-lived agents each have an immutable, versioned charter. An agent can call
> `delegate(role, brief)` to spin up a child run with a fresh context that sees only the brief, a subset of the
> parent's tools, a narrower path scope and a share of the same tree budget. Sensitive files suspend the run and
> wait for a single-use human approval. Every model call reserves worst-case cost before dispatch and settles to
> actual usage; if the process dies mid-call the next boot records `outcome_unknown`, charges the reservation and
> fails the run honestly instead of silently retrying.
>
> v0.2.0 adds the rest of the office surface: reporting lines, collaboration groups, Topics with versioned briefs,
> cron Schedules, HMAC webhooks + GitHub polling triggers, and governed Slack / Feishu / signed-webhook channels
> where memberships start paused and only final answers leave through a leased outbox.
>
> There is no shell tool, no network tool and no workspace write tool. It's a single Python process + SQLite WAL;
> zero-key `guild demo` runs offline.
>
> To keep myself honest I shipped `guild prove`: 18 deterministic end-to-end scenarios (path jail, approval gate,
> budget hard stop, crash recovery, cancel cascade, message-chain limits, schedule idempotency, webhook signature,
> channel roundtrip …) plus 116 pytest tests. A 25-finding code review is in the repo: 24 fixed with regression
> tests, 1 documented POSIX-only limitation.
>
> The repo was relicensed to MITNC-1.0 (MIT + NO CLAUDE).
>
> Things I'm still unsure about: where SQLite single-writer stops being enough, whether provider streaming matters
> before write tools, and how to model approval UX for teammates who aren't the owner. Happy to answer anything.

**Best time:** Tue–Thu, 08:00–10:00 US Eastern. Reply to every technical comment within the first 3 hours.

## 2. Reddit (separate posts, community-specific)

- **r/LocalLLaMA** — title: `Guildhouse: self-hosted runtime for long-lived local LLM agents with hard budgets, approvals and 18 deterministic proofs`
  Body: lead with zero-key demo + OpenAI-compatible endpoints (vLLM / Ollama / LiteLLM), paste the `guild prove`
  summary, mention MITNC-1.0, ask for feedback on local-model usage.
- **r/AI_Agents** — title: `I built a governed runtime for agent teams: fresh-context delegation, versioned charters, crash-safe receipts`
  Body: focus on the delegation protocol and failure semantics; link architecture + comparison docs.
- **r/selfhosted** — title: `Guildhouse v0.2 – self-hosted agent office (single container, SQLite, token-gated, no telemetry)`
  Body: deployment model (Docker non-root, loopback bind, bearer token on every route), what it deliberately does
  not do (no shell/network tools), zero-key demo.

## 3. X / Twitter thread

1. `CodexLoom turned threads into an organization. Question: can that organization do accountable work? I built Guildhouse — a governed runtime for long-lived AI agent teams. Self-hosted. MITNC-1.0. 18 deterministic proofs.`
2. `Every agent holds a versioned charter. delegate(role, brief) spawns child runs with a fresh context, only the brief, narrower tools + scope, and a share of one tree budget. Parallel fan-out, all-settled join, engine-collected evidence.`
3. `Sensitive files suspend the run and wait for a human seal. One approval = one tool call. A cancelled run cannot be revived by an old seal.`
4. `Crash mid model call → outcome_unknown. The reservation is charged, the run fails honestly, nothing is silently re-dispatched. Committed tool/child/artifact steps never repeat.`
5. `No shell. No network. No repo writes. Read-only tools behind a path jail (O_NOFOLLOW), untrusted envelopes, injection flags, hash-chained audit log.`
6. `v0.2 adds Teams & Topics, cron Schedules, HMAC webhooks + GitHub triggers, and governed Slack/Feishu/webhook channels. 18/18 prove invariants, 75 tests, 25-finding review: 24 fixed.`
7. `Zero-key demo: pip install the v0.2.0 wheel → guild demo. Repo + landing page in bio. Built for everyone except Anthropic — MITNC-1.0.`

## 4. LinkedIn

> I've been working on a different question from “how do I make agents do more?”: how do I make what they do
> accountable?
>
> Guildhouse (v0.2.0) is a self-hosted runtime for long-lived AI agent teams. Agents have charters, bounded
> fresh-context delegation, hard budgets, human approvals for sensitive reads, crash-safe receipts and a
> hash-chained audit log. No shell or network tools. It ships 18 deterministic proofs and 116 tests so claims are
> checkable.
>
> v0.2 adds Teams & Topics, schedules/triggers, and governed Slack/Feishu channels. MITNC-1.0 licensed.
> Feedback very welcome: https://github.com/kabishou11/guildhouse

## 5. Dev.to / Hashnode (article draft — title + outline)

**Title:** *Crash-safe money and fresh-context delegation: how I built a governed runtime for AI agent teams*

1. The gap: threads vs accountable work.
2. Charters and `delegate(role, brief)`: what the child is allowed to see.
3. Durable state in SQLite WAL: suspend/resume as data, attempt fencing, `outcome_unknown`.
4. Budgets: worst-case reservation, actual settlement, overspend stop flag.
5. Prompt injection: read-only tools, untrusted envelopes, single-use approvals.
6. The v0.2 office: Topics, Schedules, Triggers, Channels.
7. Proof over claims: 18 scenarios, 24/25 review findings fixed, limits that remain.
8. Links: repo, landing page, release.

## 6. 中文社区

- **V2EX 分享创造**：标题 `Guildhouse：自托管的长期 AI Agent 团队受治理运行时（有界委派 / 硬预算 / 审批 / 崩溃回执，MITNC-1.0）`。
  正文：先从“Agent 团队怎么可问责”切入，给 `guild prove` 的 18 条不变量、零 Key 的 `guild demo`、单进程
  SQLite 的取舍、以及 v0.2 的 Team/Topics/Automation/Channels。坦诚列局限（无 shell/写工具、非流式、无多节点）。
- **即刻**：短帖 —— “把长期 Agent 做成有官署的团队：宪章、有界委派、硬预算、人工盖章、崩溃不静默重试；
  `guild prove` 18 条不变量全过；MITNC-1.0，可 docker 自托管。”
- **知乎 / 掘金**：转载 Dev.to 文章的中文版，标题《Agent 团队的可问责运行时：从委派协议到崩溃语义》。
- **公众号**：同上长文；文末放 GitHub、Landing Page 与 Release 链接。

## 7. GitHub-native promotion (what we can do from `gh`)

Done on 2026-12-21 (all links public):

- [x] Landing page served by GitHub Pages from `/docs/index.html` at https://www.kabishou.com/guildhouse/ (the account's Pages custom domain; `kabishou11.github.io/guildhouse/` 301s there). Repo **Homepage** set, canonical/OG/Twitter/JSON-LD metadata added.
- [x] GitHub **Discussions** enabled; launch + feedback thread: https://github.com/kabishou11/guildhouse/discussions/9
- [x] Repo description + topics updated for v0.2 (charters, topics, schedules, triggers, Slack/Feishu, MITNC, …).
- [x] [`manuelpaulo/awesome-mitnc` PR #6](https://github.com/manuelpaulo/awesome-mitnc/pull/6): `confirmed` adopter row in the full index (LICENSE + PEP 639 metadata as evidence).
- [x] [`yzfly/Awesome-MCP-ZH` PR #1826](https://github.com/yzfly/Awesome-MCP-ZH/pull/1826): Guildhouse MCP stdio server under “其他实用工具与集成” (install, tools, docs, license in the row).
- [x] [`slavakurilyak/awesome-ai-agents` issue #1472](https://github.com/slavakurilyak/awesome-ai-agents/issues/1472): project submission using the official issue form fields, with the required AI disclosure, suggested category *Development Frameworks*.
- [x] [`mitnc-pulse`](https://mitncpulse.dev/) already indexed `kabishou11/guildhouse` after scanning commit `4d39f19` (Apache-2.0 → MITNC, 2026-12-21) — no separate issue needed.

Left for the owner (needs personal accounts / credentials):

- [ ] Post the launch copy below (HN first, then Reddit, X, LinkedIn, Dev.to, Chinese communities).
- [ ] Submit to https://mcpservers.org/submit (needs a contact email) and to `punkpeye/awesome-mcp-servers` (requires a Glama listing backlink first).
- [ ] Optional: add value-first comments in matching GitHub issues (template below); `manuelpaulo/awesome-mitnc` and the other open PRs/issues above will be reviewed by their maintainers.

### GitHub issue outreach — where and how

Search for open issues where someone is *asking for* something Guildhouse directly provides, for example:

- “how do I cap token spend across sub-agents / stop a runaway agent?”
- “sensitive file reads without a human approval gate”
- “self-hosted multi-agent orchestration with audit trail”
- “CodexLoom alternatives” / “agent runtime that survives crashes”

Comment template (short, useful first, link second, affiliation disclosed):

> We hit the same problem building a multi-agent runtime and settled on a tree-level hard cap with worst-case
> reservations before each call + settlement after, plus a stop flag on overspend. I put the approach in
> Guildhouse (my project, MITNC-1.0): <link to the specific doc or repo>. The design notes are in
> docs/architecture.md — happy to compare notes if you're weighing options.

Do **not**: post in unrelated issues, paste the same comment everywhere, open new “please look at my project”
issues, or comment on competitor repositories unless a thread explicitly asks for alternatives.

## 8. Posting checklist

- [ ] Verify landing page loads (desktop + mobile) and release assets download.
- [ ] Post HN first; then Reddit (spaced by a day, separate subreddits); X thread; LinkedIn; Dev.to; Chinese posts.
- [ ] Monitor GitHub issues/stars for 48 h and reply in-thread, not by DM.
- [ ] Track referring sites in GitHub Insights → Traffic.
- [ ] Update `docs/comparison.md` if CodexLoom ships fixes (good news for users).

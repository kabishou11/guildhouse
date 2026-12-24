"""Durable run execution.

Core rule: only a committed state transition makes work runnable, and every
side effect is committed atomically with its idempotency key.

- The reconciler is a query over committed state, not a second control plane.
- An executor claims a queued run with a CAS attempt bump, then runs until it
  finishes or hits a suspension point (`waiting_approval`, `waiting_children`).
- Approvals, delegated children, artifacts and messages are idempotent on
  (run, tool_call) keys, so crash recovery never duplicates effects.
- A model call in flight during a crash is ambiguous: its reservation is
  charged conservatively, the call is marked `outcome_unknown`, and the run
  stops honestly instead of silently re-dispatching.
"""

from __future__ import annotations

import asyncio
import contextlib
import fcntl
import logging
import time
from pathlib import Path
from typing import Any

import httpx

from .audit import append_audit
from .automations import AutomationService, prepare_github_events
from .budget import (
    compute_cost,
    estimate_prompt_tokens,
    estimate_reserve_usd,
    get_tree,
    release_tree,
    reserve_tree,
    settle_tree,
)
from .channels import ChannelService
from .config import Config
from .db import Database
from .events import append_event
from .gateway import record_thread_turn
from .jail import JailError
from .ledger import (
    TERMINAL_STATUSES,
    apply_response,
    build_child_report,
    last_assistant_text,
    normalize_tool_call_ids,
    settle_prepared_as_unknown,
)
from .policy import (
    BASE_TOOLS,
    PolicyError,
    approval_requirement,
    is_sensitive_path,
    normalize_rel_path,
    scope_is_subset,
    validate_brief,
)
from .prompts import build_child_user_message, build_system_prompt
from .providers import ProviderError, ProviderRouter
from .service import BadRequest, Conflict, NotFound, Service, _charter_dict, evidence_add, fts_add
from .tools import (
    ARTIFACT_MIME_TYPES,
    MAX_ARTIFACT_BYTES,
    SendMessageArgs,
    WriteArtifactArgs,
    build_tool_schemas,
    execute_read_tool,
    normalize_scope_paths,
    validate_artifact_name,
    validate_tool_args,
)
from .topics import TopicPolicyError, TopicService
from .untrusted import wrap_untrusted
from .util import canonical_json, jdump, jload, make_id, now_iso, sha256_hex, truncate

log = logging.getLogger("guildhouse.runtime")


class SimulatedCrash(BaseException):
    """Test/failpoint crash. Leaves committed state untouched, like SIGKILL."""


def _empty_checkpoint() -> dict[str, Any]:
    return {"messages": [], "pending": [], "turns": 0, "pending_call_id": None}


class Runtime:
    def __init__(
        self,
        db: Database,
        config: Config,
        service: Service,
        router: ProviderRouter,
        topics: TopicService | None = None,
        automations: AutomationService | None = None,
        channels: ChannelService | None = None,
        github_transport: httpx.AsyncBaseTransport | None = None,
    ):
        self.db = db
        self.config = config
        self.service = service
        self.router = router
        self.topics = topics or TopicService(db)
        self.automations = automations or AutomationService(db)
        self.channels = channels or ChannelService(db, retry_base_s=config.outbox_retry_base_s)
        self.github_transport = github_transport
        self._poller_task: asyncio.Task[Any] | None = None
        self._channels_task: asyncio.Task[Any] | None = None
        self.failpoints: dict[str, int] = {}
        self._tasks: dict[str, asyncio.Task[Any]] = {}
        self._stop_evt: asyncio.Event | None = None
        self._wake_evt: asyncio.Event | None = None
        self._loop_task: asyncio.Task[Any] | None = None
        self._lock_fh: Any = None
        self._started = False
        self._draining = False

    # ----------------------------------------------------------- lifecycle
    async def start(self) -> None:
        if self._started:
            return
        self.config.data_dir.mkdir(parents=True, exist_ok=True)
        self._acquire_lock(self.config.lock_path)
        self._draining = False
        self._stop_evt = asyncio.Event()
        self._wake_evt = asyncio.Event()
        self._recover_stale_runs()
        self._started = True
        self._loop_task = asyncio.create_task(self._loop(), name="guildhouse-reconciler")
        self._poller_task = asyncio.create_task(self._github_poll_loop(), name="guildhouse-github-poller")
        self._channels_task = asyncio.create_task(self._channels_loop(), name="guildhouse-channels-outbox")

    async def stop(self, drain_s: float | None = None) -> None:
        """Stop the runtime.

        ``drain_s`` (default: ``config.drain_s``) lets active executors finish their
        current step so a normal shutdown does not turn an in-flight model call into
        an ``outcome_unknown`` crash. No new work is started while draining. When
        the grace period expires, remaining tasks are cancelled and left for crash
        recovery on the next start (reservations charged conservatively).
        """
        if not self._started:
            return
        self._draining = True
        if self._wake_evt is not None:
            self._wake_evt.set()
        wait_s = float(self.config.drain_s if drain_s is None else drain_s)
        if wait_s > 0 and self._tasks:
            deadline = asyncio.get_running_loop().time() + wait_s
            while self._tasks and asyncio.get_running_loop().time() < deadline:
                await asyncio.sleep(0.05)
        self._started = False
        if self._stop_evt is not None:
            self._stop_evt.set()
        if self._wake_evt is not None:
            self._wake_evt.set()
        tasks: list[asyncio.Task[Any]] = []
        if self._loop_task is not None:
            tasks.append(self._loop_task)
        if self._poller_task is not None:
            tasks.append(self._poller_task)
        if self._channels_task is not None:
            tasks.append(self._channels_task)
        tasks.extend(self._tasks.values())
        for task in tasks:
            task.cancel()
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)
        self._tasks.clear()
        self._loop_task = None
        self._poller_task = None
        self._channels_task = None
        self._release_lock()

    def _acquire_lock(self, path: Path) -> None:
        fh = open(path, "a+")
        try:
            fcntl.flock(fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            fh.close()
            raise RuntimeError(
                f"another Guildhouse process is already using {self.config.data_dir} (lock: {path})"
            ) from exc
        fh.seek(0)
        fh.truncate()
        fh.write(str(int(time.time() * 1000)))
        fh.flush()
        self._lock_fh = fh

    def _release_lock(self) -> None:
        if self._lock_fh is not None:
            with contextlib.suppress(OSError):
                fcntl.flock(self._lock_fh.fileno(), fcntl.LOCK_UN)
            with contextlib.suppress(OSError):
                self._lock_fh.close()
            self._lock_fh = None

    def _recover_stale_runs(self) -> None:
        with self.db.write() as conn:
            stale = conn.execute("SELECT id FROM runs WHERE status = 'running'").fetchall()
            if not stale:
                return
            now = now_iso()
            conn.execute("UPDATE runs SET status = 'queued', updated_at = ? WHERE status = 'running'", (now,))
            append_audit(conn, "system", "runtime.recovered", "runtime", "", {"requeued_runs": [r["id"] for r in stale]})

    def wake(self) -> None:
        if self._wake_evt is not None:
            self._wake_evt.set()

    def cancel_tasks(self, run_ids: list[str]) -> None:
        for rid in run_ids:
            task = self._tasks.get(rid)
            if task is not None and not task.done():
                task.cancel()

    def _failpoint(self, name: str) -> None:
        count = self.failpoints.get(name, 0)
        if count > 0:
            self.failpoints[name] = count - 1
            raise SimulatedCrash(name)

    # ------------------------------------------------------ channel outbox
    async def _channels_loop(self) -> None:
        assert self._stop_evt is not None
        while not self._stop_evt.is_set():
            try:
                if not self._draining:
                    await self.channels.process_outbox()
            except asyncio.CancelledError:
                raise
            except Exception:  # pragma: no cover - outbox worker must never die
                log.exception("channel outbox tick failed")
            try:
                await asyncio.wait_for(self._stop_evt.wait(), timeout=0.3)
            except TimeoutError:
                pass

    # ------------------------------------------------------ github triggers
    async def _github_poll_loop(self) -> None:
        assert self._stop_evt is not None
        while not self._stop_evt.is_set():
            try:
                if not self._draining:
                    await self._poll_github_triggers_once()
            except asyncio.CancelledError:
                raise
            except Exception:  # pragma: no cover - defensive: poller must never die
                log.exception("github trigger poller tick failed")
            try:
                await asyncio.wait_for(self._stop_evt.wait(), timeout=0.4)
            except TimeoutError:
                pass

    async def _poll_github_triggers_once(self) -> None:
        import os

        due = self.automations.github_due()
        for trig in due[:5]:
            if self._draining or (self._stop_evt is not None and self._stop_evt.is_set()):
                return
            cfg = trig["config"]
            kind = trig["kind"]
            interval = int(cfg.get("interval_s", 30))
            api_base = cfg.get("api_base", "https://api.github.com").rstrip("/")
            repo = cfg["repo"]
            headers = {"Accept": "application/vnd.github+json", "X-GitHub-Api-Version": "2022-11-28", "User-Agent": "guildhouse"}
            token = os.environ.get(cfg.get("token_env", "GITHUB_TOKEN"), "")
            if token:
                headers["Authorization"] = f"Bearer {token}"
            if kind == "github_pull_request":
                url, params = f"{api_base}/repos/{repo}/pulls", {"state": "open", "sort": "updated", "direction": "desc", "per_page": 30}
            else:
                url, params = f"{api_base}/repos/{repo}/actions/runs", {"per_page": 30}
            try:
                async with httpx.AsyncClient(transport=self.github_transport, timeout=15.0) as client:
                    resp = await client.get(url, params=params, headers=headers)
                if resp.status_code >= 400:
                    raise RuntimeError(f"GitHub API HTTP {resp.status_code}")
                data = resp.json()
                if kind == "github_pull_request":
                    items = data if isinstance(data, list) else (data.get("items") if isinstance(data, dict) else []) or []
                else:
                    items = (data.get("workflow_runs") if isinstance(data, dict) else None) or (data.get("items") if isinstance(data, dict) else None) or []
                events = prepare_github_events(kind, cfg, {"items": items})
                self.automations.apply_github_poll(trig["id"], events, interval_s=interval)
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                self.automations.record_github_error(trig["id"], f"{exc.__class__.__name__}: {exc}", interval)

    # ----------------------------------------------------------- scheduler
    async def _loop(self) -> None:
        assert self._stop_evt is not None and self._wake_evt is not None
        while not self._stop_evt.is_set():
            self._wake_evt.clear()
            try:
                self.reconcile()
            except asyncio.CancelledError:
                raise
            except Exception:  # pragma: no cover - defensive
                log.exception("reconciler tick failed")
            # Yield once so freshly scheduled executors can claim their runs before
            # the next reconciler pass inspects the database.
            await asyncio.sleep(0)
            if self._wake_evt.is_set():
                continue
            try:
                await asyncio.wait_for(self._wake_evt.wait(), timeout=0.25)
            except TimeoutError:
                pass

    def reconcile(self) -> None:
        """Joins, message dispatch, and starting eligible runs. Idempotent."""
        if self._draining:
            return
        rows = self.db.fetchall("SELECT id FROM runs WHERE status = 'waiting_children' ORDER BY created_at ASC")
        for r in rows:
            self._reconcile_join(r["id"])
        self._cancel_orphaned_children()
        self.automations.fire_due_schedules()
        self._dispatch_messages()
        self._start_eligible()

    def _dispatch_messages(self) -> None:
        with self.db.write() as conn:
            # Filtering by agent status in SQL keeps paused recipients from occupying the
            # batch limit and starving later messages for active agents.
            rows = conn.execute(
                """SELECT m.* FROM messages m
                   JOIN agents a ON a.id = m.agent_id AND a.status = 'active'
                   WHERE m.status = 'queued' AND m.run_id IS NULL
                   ORDER BY m.created_at ASC, m.id ASC LIMIT 20"""
            ).fetchall()
            for msg in rows:
                self.service.dispatch_queued_message(conn, msg)

    def _start_eligible(self) -> None:
        """Start queued runs that are eligible right now.

        Eligibility (active agent, no busy root for the agent, live parent) is filtered
        in SQL and the queue is consumed page by page, so paused agents or runs blocked
        by max_parallel never starve later work behind a fixed LIMIT.
        """
        capacity = int(self.config.max_concurrent_runs)
        if len(self._tasks) >= capacity:
            return
        base_sql = """SELECT r.* FROM runs r
                      JOIN agents a ON a.id = r.agent_id AND a.status = 'active'
                      WHERE r.status = 'queued'
                        AND (r.kind = 'delegation' OR NOT EXISTS (
                            SELECT 1 FROM runs x WHERE x.agent_id = r.agent_id AND x.kind = 'root' AND x.id != r.id
                              AND x.status IN ('running', 'waiting_approval', 'waiting_children')))
                        AND (r.kind = 'root' OR EXISTS (
                            SELECT 1 FROM runs p WHERE p.id = r.parent_run_id
                              AND p.status NOT IN ('completed', 'partial', 'failed', 'cancelled')))"""
        scheduled_root_agents: set[str] = set()
        scheduled_children: dict[str, int] = {}
        cursor_created: str | None = None
        cursor_id: str | None = None
        while len(self._tasks) < capacity:
            if cursor_id is None:
                rows = self.db.fetchall(base_sql + " ORDER BY r.created_at ASC, r.id ASC LIMIT 200")
            else:
                rows = self.db.fetchall(
                    base_sql
                    + " AND (r.created_at > ? OR (r.created_at = ? AND r.id > ?)) ORDER BY r.created_at ASC, r.id ASC LIMIT 200",
                    (cursor_created, cursor_created, cursor_id),
                )
            if not rows:
                break
            for r in rows:
                cursor_created, cursor_id = r["created_at"], r["id"]
                if len(self._tasks) >= capacity:
                    break
                rid = r["id"]
                if rid in self._tasks:
                    continue
                if r["kind"] == "root":
                    if r["agent_id"] in scheduled_root_agents:
                        continue
                    scheduled_root_agents.add(r["agent_id"])
                else:
                    parent = self.db.fetchone("SELECT * FROM runs WHERE id = ?", (r["parent_run_id"],))
                    if parent is None or parent["status"] in TERMINAL_STATUSES:
                        self._cancel_orphan(rid)
                        continue
                    charter_row = self.db.fetchone("SELECT delegates FROM charters WHERE id = ?", (parent["charter_id"],))
                    max_parallel = int((jload(charter_row["delegates"], {}) if charter_row else {}).get("max_parallel", 2))
                    active_siblings = self.db.fetchone(
                        "SELECT COUNT(*) AS n FROM runs WHERE parent_run_id = ? AND status = 'running'", (parent["id"],)
                    )["n"]
                    already = scheduled_children.get(parent["id"], 0)
                    if active_siblings + already >= max_parallel:
                        continue
                    scheduled_children[parent["id"]] = already + 1
                task = asyncio.create_task(self._execute_wrapper(rid), name=f"run:{rid}")
                self._tasks[rid] = task
            if len(rows) < 200:
                break

    def _cancel_orphaned_children(self) -> None:
        rows = self.db.fetchall(
            """SELECT r.id FROM runs r LEFT JOIN runs p ON p.id = r.parent_run_id
               WHERE r.status = 'queued' AND r.kind = 'delegation'
                 AND (p.id IS NULL OR p.status IN ('completed', 'partial', 'failed', 'cancelled'))"""
        )
        for row in rows:
            self._cancel_orphan(row["id"])

    def _cancel_orphan(self, run_id: str) -> None:
        with self.db.write() as conn:
            row = conn.execute("SELECT * FROM runs WHERE id = ?", (run_id,)).fetchone()
            if row is None or row["status"] in TERMINAL_STATUSES:
                return
            now = now_iso()
            conn.execute(
                "UPDATE runs SET status = 'cancelled', termination_reason = 'parent_gone', ended_at = ?, updated_at = ? WHERE id = ?",
                (now, now, run_id),
            )
            append_event(conn, row["session_id"], "run.cancelled", {"run_id": run_id, "reason": "parent_gone"}, run_id=run_id)

    async def _execute_wrapper(self, run_id: str) -> None:
        try:
            await self._execute(run_id)
        except asyncio.CancelledError:
            pass
        except SimulatedCrash:
            # Deliberately leave the run 'running' so the next start exercises recovery.
            pass
        except Exception as exc:  # pragma: no cover - defensive
            log.exception("run %s crashed", run_id)
            self._fail_internal(run_id, exc)
        finally:
            self._tasks.pop(run_id, None)
            self.wake()

    def _fail_internal(self, run_id: str, exc: Exception) -> None:
        try:
            with self.db.write() as conn:
                row = conn.execute("SELECT * FROM runs WHERE id = ?", (run_id,)).fetchone()
                if row is None or row["status"] in TERMINAL_STATUSES:
                    return
                cp = self._load_checkpoint(dict(row))
                if cp.get("pending_call_id"):
                    settle_prepared_as_unknown(conn, dict(row), cp)
                row = dict(conn.execute("SELECT * FROM runs WHERE id = ?", (run_id,)).fetchone())
                self._finalize_tx(
                    conn, row, int(row["attempt"]), status="failed", reason="internal_error",
                    summary=last_assistant_text(cp) or None, error=f"{exc.__class__.__name__}: {exc}"[:500], checkpoint=cp,
                )
        except Exception:  # pragma: no cover
            log.exception("failed to record internal error for run %s", run_id)

    def _reconcile_join(self, parent_id: str) -> bool:
        """Resolve terminal delegated children into a waiting parent; requeue when all resolved."""
        with self.db.write() as conn:
            row = conn.execute("SELECT * FROM runs WHERE id = ?", (parent_id,)).fetchone()
            if row is None or row["status"] != "waiting_children":
                return False
            parent = dict(row)
            cp = self._load_checkpoint(parent)
            pending = cp.get("pending") or []
            changed = False
            needs_executor = False
            fx: dict[str, list[Any]] = {"flags": []}
            still_waiting = False
            for item in pending:
                if item.get("result") is not None:
                    continue
                if item.get("name") == "delegate":
                    if item.get("child_run_id"):
                        if self._resolve_delegate_item(conn, parent, item, fx):
                            changed = True
                        else:
                            still_waiting = True
                    else:
                        # A delegate item without a child row (legacy/partial state): only an
                        # executor can materialise it, so hand the run back once siblings settle.
                        needs_executor = True
                else:
                    still_waiting = True
            self._apply_flag_fx(conn, parent, fx)
            now = now_iso()
            unresolved = [it for it in pending if it.get("result") is None]
            if needs_executor and not still_waiting:
                conn.execute(
                    "UPDATE runs SET checkpoint = ?, status = 'queued', updated_at = ? WHERE id = ? AND status = 'waiting_children'",
                    (jdump(cp), now, parent_id),
                )
                append_event(conn, parent["session_id"], "run.status", {"run_id": parent_id, "status": "queued", "reason": "pending_delegations"}, run_id=parent_id)
                return True
            if not changed:
                return False
            if not unresolved and not still_waiting:
                msgs = cp.setdefault("messages", [])
                for item in pending:
                    res = item["result"]
                    msgs.append(
                        {
                            "role": "tool",
                            "tool_call_id": item["id"],
                            "name": item["name"],
                            "content": res["content"],
                            "is_error": bool(res.get("is_error")),
                        }
                    )
                cp["pending"] = []
                conn.execute(
                    "UPDATE runs SET checkpoint = ?, status = 'queued', updated_at = ? WHERE id = ? AND status = 'waiting_children'",
                    (jdump(cp), now, parent_id),
                )
                append_event(conn, parent["session_id"], "run.status", {"run_id": parent_id, "status": "queued", "reason": "children_joined"}, run_id=parent_id)
                self._requeue_ancestors_if_joined(conn, parent)
                return True
            conn.execute(
                "UPDATE runs SET checkpoint = ?, updated_at = ? WHERE id = ? AND status = 'waiting_children'",
                (jdump(cp), now, parent_id),
            )
            return False

    def _requeue_ancestors_if_joined(self, conn: Any, run: dict[str, Any]) -> None:
        # A child finishing never directly requeues its parent here; the parent's own
        # waiting_children reconciliation handles that on the next tick.
        return None

    # ----------------------------------------------------------- execution
    def _ctx(self, conn: Any, run_id: str) -> dict[str, Any]:
        run = dict(conn.execute("SELECT * FROM runs WHERE id = ?", (run_id,)).fetchone())
        agent = dict(conn.execute("SELECT * FROM agents WHERE id = ?", (run["agent_id"],)).fetchone())
        charter_row = conn.execute("SELECT * FROM charters WHERE id = ?", (run["charter_id"],)).fetchone()
        charter = _charter_dict(charter_row)
        session = dict(conn.execute("SELECT * FROM sessions WHERE id = ?", (run["session_id"],)).fetchone())
        tree = get_tree(conn, run["session_id"])
        return {
            "run": run,
            "agent": agent,
            "charter_row": dict(charter_row),
            "charter": charter,
            "session": session,
            "tree": tree,
            "run_tools": jload(run.get("tools"), []) or [],
            "scope_paths": jload(run.get("scope_paths"), ["."]) or ["."],
            "checkpoint": self._load_checkpoint(run),
        }

    @staticmethod
    def _load_checkpoint(run: dict[str, Any]) -> dict[str, Any]:
        cp = jload(run.get("checkpoint"), None)
        if not isinstance(cp, dict):
            cp = _empty_checkpoint()
        cp.setdefault("messages", [])
        cp.setdefault("pending", [])
        cp.setdefault("turns", 0)
        cp.setdefault("pending_call_id", None)
        return cp

    def _update_run(self, conn: Any, run_id: str, attempt: int, *, require_status: str | None = "running", **fields: Any) -> bool:
        sets = ", ".join(f"{key} = ?" for key in fields) + ", updated_at = ?"
        params: list[Any] = [*fields.values(), now_iso(), run_id, attempt]
        sql = f"UPDATE runs SET {sets} WHERE id = ? AND attempt = ?"
        if require_status is not None:
            sql += " AND status = ?"
            params.append(require_status)
        cur = conn.execute(sql, tuple(params))
        return cur.rowcount == 1

    async def _execute(self, run_id: str) -> None:
        # ---- claim (sync, before first await)
        with self.db.write() as conn:
            row = conn.execute("SELECT * FROM runs WHERE id = ?", (run_id,)).fetchone()
            if row is None or row["status"] != "queued":
                return
            attempt = int(row["attempt"]) + 1
            now = now_iso()
            cur = conn.execute(
                "UPDATE runs SET status = 'running', attempt = ?, started_at = COALESCE(started_at, ?), updated_at = ? WHERE id = ? AND status = 'queued'",
                (attempt, now, now, run_id),
            )
            if cur.rowcount != 1:
                return
            ctx = self._ctx(conn, run_id)
            append_audit(conn, "system", "run.started", "run", run_id, {"attempt": attempt, "kind": ctx["run"]["kind"]}, session_id=ctx["run"]["session_id"])
            append_event(
                conn,
                ctx["run"]["session_id"],
                "run.started",
                {
                    "run_id": run_id,
                    "agent": ctx["agent"]["name"],
                    "agent_title": ctx["agent"]["title"],
                    "attempt": attempt,
                    "depth": ctx["run"]["depth"],
                    "kind": ctx["run"]["kind"],
                    "goal_preview": truncate(ctx["run"]["goal"], 160),
                },
                run_id=run_id,
            )
        t0 = time.monotonic()
        active_base = int(ctx["run"]["active_ms"] or 0)

        def elapsed_ms() -> int:
            return int((time.monotonic() - t0) * 1000)

        # ---- recover an ambiguous model call left by a crash/restart
        checkpoint = ctx["checkpoint"]
        if checkpoint.get("pending_call_id"):
            with self.db.write() as conn:
                run_row = dict(conn.execute("SELECT * FROM runs WHERE id = ?", (run_id,)).fetchone())
                if run_row["status"] != "running" or int(run_row["attempt"]) != attempt:
                    return
                call = conn.execute("SELECT * FROM llm_calls WHERE id = ?", (checkpoint["pending_call_id"],)).fetchone()
                if call is not None and call["status"] == "completed":
                    from .providers.base import LLMResponse

                    resp = LLMResponse.from_dict(jload(call["response_json"], {}))
                    cp = checkpoint
                    cp["pending_call_id"] = None
                    apply_response(cp, resp, int(call["call_index"]))
                    conn.execute("UPDATE runs SET checkpoint = ?, turns = ?, updated_at = ? WHERE id = ? AND attempt = ?", (jdump(cp), max(int(run_row["turns"]), int(call["call_index"]) + 1), now_iso(), run_id, attempt))
                else:
                    info = settle_prepared_as_unknown(conn, run_row, checkpoint)
                    cp = info["checkpoint"]
                    run_row = dict(conn.execute("SELECT * FROM runs WHERE id = ?", (run_id,)).fetchone())
                    if info["kind"] == "unknown":
                        self._finalize_tx(
                            conn, run_row, attempt, status="failed", reason="outcome_unknown",
                            summary="The model call was in flight when the process stopped. Its outcome is unknown, so this run was not retried automatically.",
                            error="outcome_unknown: the provider may have processed and billed this call", checkpoint=cp, active_ms=active_base + elapsed_ms(),
                        )
                    elif info["kind"] == "released":
                        self._finalize_tx(
                            conn, run_row, attempt, status="failed", reason="provider_error",
                            summary="The model call was rejected by the provider before this process restarted.",
                            error="provider_error (recovered)", checkpoint=cp, active_ms=active_base + elapsed_ms(),
                        )
                    else:
                        self._finalize_tx(
                            conn, run_row, attempt, status="failed", reason="outcome_unknown",
                            summary="The model call state could not be determined after restart; the run was stopped safely.",
                            error="outcome_unknown", checkpoint=cp, active_ms=active_base + elapsed_ms(),
                        )
                    return

        # ---- main loop
        while True:
            run_row = self.db.fetchone("SELECT * FROM runs WHERE id = ?", (run_id,))
            if run_row is None:
                return
            run = dict(run_row)
            if run["status"] == "cancelled":
                return
            if run["status"] != "running" or int(run["attempt"]) != attempt:
                return
            checkpoint = self._load_checkpoint(run)
            pending = checkpoint.get("pending") or []
            unresolved = [it for it in pending if it.get("result") is None]

            if not unresolved:
                stop_after = await self._step_model(run_id, attempt, checkpoint, active_base, elapsed_ms)
                if stop_after:
                    return
                continue

            stop_after = await self._step_tools(run_id, attempt, checkpoint, active_base, elapsed_ms)
            if stop_after:
                return

    # ----------------------------------------------------------- model step
    def _limit_outcome(self, checkpoint: dict[str, Any]) -> tuple[str, str]:
        text = last_assistant_text(checkpoint)
        return ("partial" if text else "failed"), text

    async def _step_model(
        self,
        run_id: str,
        attempt: int,
        checkpoint: dict[str, Any],
        active_base: int,
        elapsed_ms: Any,
    ) -> bool:
        """One model turn. Returns True when the executor must exit."""
        conn = self.db.read()
        ctx = self._ctx(conn, run_id)
        run, agent, charter, session, tree = ctx["run"], ctx["agent"], ctx["charter"], ctx["session"], ctx["tree"]
        run_tools = ctx["run_tools"]
        budget_cfg = charter["budget"]
        max_turns = int(budget_cfg.get("max_turns", 12))
        max_wall_ms = int(budget_cfg.get("max_wall_s", 300)) * 1000
        max_out = int(budget_cfg.get("max_output_tokens", 2048))
        run_cap = float(budget_cfg.get("max_cost_usd", 2.0))

        def finish_limit(reason: str, error: str | None = None) -> bool:
            with self.db.write() as wc:
                r2 = dict(wc.execute("SELECT * FROM runs WHERE id = ?", (run_id,)).fetchone())
                status, summ = self._limit_outcome(checkpoint)
                self._finalize_tx(
                    wc, r2, attempt, status=status, reason=reason, summary=summ, error=error,
                    checkpoint=checkpoint, active_ms=active_base + elapsed_ms(),
                )
            return True

        if int(run["turns"]) >= max_turns:
            return finish_limit("max_turns", f"turn limit reached ({max_turns})")
        if active_base + elapsed_ms() >= max_wall_ms:
            return finish_limit("max_time", f"active wall-time limit reached ({max_wall_ms // 1000}s)")
        if tree["stop_flag"]:
            return finish_limit("budget_exhausted", f"task-tree budget stop: {tree.get('stop_reason')}")
        model = charter["model"]
        pricing = self.router.pricing_for(model)
        if pricing is None:
            with self.db.write() as wc:
                r2 = dict(wc.execute("SELECT * FROM runs WHERE id = ?", (run_id,)).fetchone())
                self._finalize_tx(wc, r2, attempt, status="failed", reason="provider_error", summary=None, error=f"no price configured for model {model}", checkpoint=checkpoint, active_ms=active_base + elapsed_ms())
            return True
        delegate_roles = (charter["delegates"].get("roles") or []) if "delegate" in run_tools else []
        tools_schema = build_tool_schemas(run_tools, delegate_roles)
        system_prompt = build_system_prompt(
            agent_name=agent["name"],
            title=agent["title"] or agent["name"],
            charter=charter,
            tools=run_tools,
            tree_cap_usd=float(tree["cap_usd"]),
            depth=int(run["depth"]),
            max_depth=int(session["max_depth"]),
            is_child=run["parent_run_id"] is not None,
            workspace_scope=ctx["scope_paths"],
        )
        messages_for_call = [{"role": "system", "content": system_prompt}, *list(checkpoint.get("messages") or [])]
        prompt_est = estimate_prompt_tokens(messages_for_call, tools_schema)
        reserve = estimate_reserve_usd(pricing, prompt_est, max_out)
        if float(run["cost_usd"]) + reserve > run_cap + 1e-9:
            return finish_limit("budget_exhausted", "per-run charter budget would be exceeded by the next model call")

        call_index = int(checkpoint.get("turns", 0))
        call_id = make_id("llc")
        request_json = jdump({"messages": messages_for_call, "tools": tools_schema, "max_output_tokens": max_out})
        request_hash = sha256_hex(canonical_json({"messages": messages_for_call, "tools": tools_schema, "max_output_tokens": max_out}))
        provider_name = model.split("/", 1)[0]

        with self.db.write() as wc:
            r2 = dict(wc.execute("SELECT * FROM runs WHERE id = ?", (run_id,)).fetchone())
            if r2["status"] != "running" or int(r2["attempt"]) != attempt:
                return True
            if not reserve_tree(wc, session["id"], reserve):
                status, summ = self._limit_outcome(checkpoint)
                self._finalize_tx(wc, r2, attempt, status=status, reason="budget_exhausted", summary=summ, error="task-tree budget cap reached before the next model call", checkpoint=checkpoint, active_ms=active_base + elapsed_ms())
                return True
            wc.execute(
                """INSERT INTO llm_calls (id, run_id, call_index, attempt, provider, model, request_hash, request_json, status, reserved_usd, created_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'prepared', ?, ?)""",
                (call_id, run_id, call_index, attempt, provider_name, model, request_hash, request_json, reserve, now_iso()),
            )
            checkpoint["pending_call_id"] = call_id
            ok = self._update_run(wc, run_id, attempt, checkpoint=jdump(checkpoint), reserved_usd=round(float(r2["reserved_usd"]) + reserve, 10))
            if not ok:
                raise RuntimeError("run fenced during model-call admission")

        self._failpoint("after_llm_prepare")

        # Gateway-originated runs stream model text into the event log (llm.delta) so the
        # WebUI run timeline shows tokens as they arrive; other origins stay quiet.
        origin_row = (
            conn.execute("SELECT origin FROM messages WHERE id = ?", (run["message_id"],)).fetchone() if run["message_id"] else None
        )
        emit_deltas = bool(origin_row is not None and origin_row["origin"] == "gateway")
        delta_buf: list[str] = []
        delta_size = 0
        delta_last = time.monotonic()

        def flush_deltas() -> None:
            nonlocal delta_size, delta_last
            if not emit_deltas or not delta_buf:
                return
            chunk = "".join(delta_buf)
            delta_buf.clear()
            delta_size = 0
            delta_last = time.monotonic()
            try:
                with self.db.write() as wc:
                    fence = wc.execute("SELECT status, attempt FROM runs WHERE id = ?", (run_id,)).fetchone()
                    if fence is None or fence["status"] != "running" or int(fence["attempt"]) != attempt:
                        return
                    append_event(wc, session["id"], "llm.delta", {"run_id": run_id, "call_id": call_id, "text": chunk}, run_id=run_id)
            except Exception:  # pragma: no cover - deltas must never break a model call
                log.exception("llm.delta event write failed for run %s", run_id)

        def on_text(piece: str) -> None:
            nonlocal delta_size, delta_last
            if not emit_deltas or not piece:
                return
            delta_buf.append(piece)
            delta_size += len(piece)
            if delta_size >= 48 or time.monotonic() - delta_last >= 0.15:
                flush_deltas()

        try:
            response = await self.router.complete_stream(model, messages_for_call, tools_schema, max_out, on_text)
        except asyncio.CancelledError:
            raise
        except ProviderError as exc:
            flush_deltas()
            with self.db.write() as wc:
                r2 = dict(wc.execute("SELECT * FROM runs WHERE id = ?", (run_id,)).fetchone())
                call = wc.execute("SELECT * FROM llm_calls WHERE id = ?", (call_id,)).fetchone()
                if call is not None and call["status"] == "prepared":
                    release_tree(wc, session["id"], reserve)
                    wc.execute("UPDATE llm_calls SET status = 'failed', completed_at = ? WHERE id = ?", (now_iso(), call_id))
                    checkpoint["pending_call_id"] = None
                    wc.execute("UPDATE runs SET reserved_usd = MAX(0, reserved_usd - ?), updated_at = ? WHERE id = ?", (reserve, now_iso(), run_id))
                    r2 = dict(wc.execute("SELECT * FROM runs WHERE id = ?", (run_id,)).fetchone())
                    if r2["status"] == "running" and int(r2["attempt"]) == attempt:
                        self._finalize_tx(wc, r2, attempt, status="failed", reason="provider_error", summary=None, error=str(exc)[:500], checkpoint=checkpoint, active_ms=active_base + elapsed_ms())
            return True
        except Exception as exc:  # unexpected adapter bug: fail honestly, never retry blindly
            flush_deltas()
            with self.db.write() as wc:
                r2 = dict(wc.execute("SELECT * FROM runs WHERE id = ?", (run_id,)).fetchone())
                call = wc.execute("SELECT * FROM llm_calls WHERE id = ?", (call_id,)).fetchone()
                if call is not None and call["status"] == "prepared":
                    release_tree(wc, session["id"], reserve)
                    wc.execute("UPDATE llm_calls SET status = 'failed', completed_at = ? WHERE id = ?", (now_iso(), call_id))
                    checkpoint["pending_call_id"] = None
                    wc.execute("UPDATE runs SET reserved_usd = MAX(0, reserved_usd - ?), updated_at = ? WHERE id = ?", (reserve, now_iso(), run_id))
                    r2 = dict(wc.execute("SELECT * FROM runs WHERE id = ?", (run_id,)).fetchone())
                    self._finalize_tx(wc, r2, attempt, status="failed", reason="provider_error", summary=None, error=f"{exc.__class__.__name__}: {exc}"[:500], checkpoint=checkpoint, active_ms=active_base + elapsed_ms())
            return True

        flush_deltas()
        self._failpoint("after_provider_response")

        normalize_tool_call_ids(response.tool_calls, call_index)
        actual = compute_cost(pricing, response.usage.prompt_tokens, response.usage.completion_tokens, response.usage.cache_read_tokens)
        now = now_iso()
        with self.db.write() as wc:
            r2 = dict(wc.execute("SELECT * FROM runs WHERE id = ?", (run_id,)).fetchone())
            call = wc.execute("SELECT * FROM llm_calls WHERE id = ?", (call_id,)).fetchone()
            if call is None or call["status"] != "prepared":
                return True
            settled = settle_tree(wc, session["id"], float(call["reserved_usd"]), actual)
            wc.execute(
                """UPDATE llm_calls SET status = 'completed', response_json = ?, prompt_tokens = ?, completion_tokens = ?,
                          cache_read_tokens = ?, cost_usd = ?, completed_at = ? WHERE id = ?""",
                (
                    jdump(response.to_dict()),
                    response.usage.prompt_tokens,
                    response.usage.completion_tokens,
                    response.usage.cache_read_tokens,
                    actual,
                    now,
                    call_id,
                ),
            )
            wc.execute(
                """INSERT OR IGNORE INTO usage_ledger
                   (session_id, run_id, agent_id, llm_call_id, provider, model, prompt_tokens, completion_tokens, cache_read_tokens, cost_usd, source, created_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'actual', ?)""",
                (
                    session["id"], run_id, run["agent_id"], call_id, provider_name, model,
                    response.usage.prompt_tokens, response.usage.completion_tokens, response.usage.cache_read_tokens, actual, now,
                ),
            )
            if r2["status"] != "running" or int(r2["attempt"]) != attempt:
                # Late response after cancel/fence: account actual spend, discard state.
                wc.execute(
                    "UPDATE runs SET cost_usd = cost_usd + ?, reserved_usd = MAX(0, reserved_usd - ?), updated_at = ? WHERE id = ?",
                    (actual, float(call["reserved_usd"]), now, run_id),
                )
                return True
            cp = self._load_checkpoint(r2)
            cp["pending_call_id"] = None
            apply_response(cp, response, call_index)
            new_reserved = max(0.0, float(r2["reserved_usd"]) - float(call["reserved_usd"]))
            cur = wc.execute(
                "UPDATE runs SET checkpoint = ?, turns = ?, cost_usd = cost_usd + ?, reserved_usd = ?, updated_at = ? WHERE id = ? AND attempt = ? AND status = 'running'",
                (jdump(cp), call_index + 1, actual, new_reserved, now, run_id, attempt),
            )
            if cur.rowcount != 1:
                return True
            append_event(
                wc, session["id"], "assistant.message",
                {
                    "run_id": run_id,
                    "agent": agent["name"],
                    "text": truncate(response.text or "", 4000),
                    "tool_calls": [{"id": tc.id, "name": tc.name} for tc in response.tool_calls],
                    "tokens_in": response.usage.prompt_tokens,
                    "tokens_out": response.usage.completion_tokens,
                    "cost_usd": actual,
                    "turn": call_index + 1,
                },
                run_id=run_id,
            )
            if settled["warn"]:
                append_event(wc, session["id"], "budget.warn", {"session_id": session["id"], "cap_usd": settled["cap_usd"], "spent_usd": settled["spent_usd"], "reserved_usd": settled["reserved_usd"]}, run_id=run_id)
                append_audit(wc, "system", "budget.warn", "session", session["id"], {"spent_usd": settled["spent_usd"], "cap_usd": settled["cap_usd"]}, session_id=session["id"])
            if settled["stop_flag"] and settled["stop_reason"] == "provider_overage":
                append_event(wc, session["id"], "budget.exceeded", {"session_id": session["id"], "reason": "provider_overage", "spent_usd": settled["spent_usd"], "cap_usd": settled["cap_usd"]}, run_id=run_id)
                append_audit(wc, "system", "budget.exceeded", "session", session["id"], {"reason": "provider_overage", "spent_usd": settled["spent_usd"]}, session_id=session["id"])
            if not response.tool_calls:
                self._finalize_tx(
                    wc, r2, attempt, status="completed", reason="completed", summary=response.text or "",
                    checkpoint=cp, active_ms=active_base + elapsed_ms(),
                )
                return True
        self._failpoint("after_llm_settle")
        return False

    # ------------------------------------------------------------ tool step
    READ_TOOL_NAMES = ("list_files", "read_file", "search_text")
    READ_TOOL_TIMEOUT_S = 10.0

    async def _precompute_read_tools(self, run_id: str, attempt: int) -> dict[str, dict[str, Any]]:
        """Run approved / non-sensitive read-only filesystem tools off the event loop.

        Filesystem I/O and user regexes never run inside the SQLite write transaction:
        results are computed in worker threads (regex has its own per-line timeout) and
        committed afterwards with the usual attempt/status guards. If the run was
        cancelled meanwhile, the caller discards these results.
        """
        out: dict[str, dict[str, Any]] = {}
        row = self.db.fetchone("SELECT * FROM runs WHERE id = ?", (run_id,))
        if row is None:
            return out
        run = dict(row)
        if run["status"] != "running" or int(run["attempt"]) != attempt:
            return out
        checkpoint = self._load_checkpoint(run)
        tools = jload(run.get("tools"), []) or []
        scope_paths = jload(run.get("scope_paths"), ["."]) or ["."]
        for item in checkpoint.get("pending") or []:
            if item.get("result") is not None:
                continue
            name = item.get("name")
            if name not in self.READ_TOOL_NAMES or name not in tools:
                continue
            raw_args = item.get("args") or {}
            try:
                parsed = validate_tool_args(name, raw_args)
            except PolicyError:
                continue  # invalid args are reported in the write phase without executing
            args_dict = parsed.model_dump(exclude_none=True)
            if approval_requirement(name, args_dict) is not None:
                args_hash = sha256_hex(canonical_json(raw_args))
                ap = self.db.fetchone(
                    "SELECT * FROM approvals WHERE run_id = ? AND tool_call_id = ? AND args_hash = ? ORDER BY created_at DESC LIMIT 1",
                    (run_id, item["id"], args_hash),
                )
                if ap is None or ap["status"] != "approved":
                    continue  # approval creation / denial is handled in the write phase
            try:
                result = await asyncio.wait_for(
                    # The worker also carries a deadline so the thread itself stops even
                    # when the await is cancelled first (empty-dir trees yield no files).
                    asyncio.to_thread(execute_read_tool, name, parsed, self.config.workspace.as_posix(), scope_paths, self.READ_TOOL_TIMEOUT_S),
                    timeout=self.READ_TOOL_TIMEOUT_S,
                )
                out[item["id"]] = {"result": result, "parsed": parsed}
            except TimeoutError:
                out[item["id"]] = {"timeout": True}
            except (PolicyError, JailError) as exc:
                out[item["id"]] = {"policy_error": exc}
            except Exception as exc:
                out[item["id"]] = {"error": exc}
        return out

    async def _step_tools(
        self,
        run_id: str,
        attempt: int,
        checkpoint: dict[str, Any],
        active_base: int,
        elapsed_ms: Any,
    ) -> bool:
        pre = await self._precompute_read_tools(run_id, attempt)
        with self.db.write() as wc:
            row = wc.execute("SELECT * FROM runs WHERE id = ?", (run_id,)).fetchone()
            if row is None:
                return True
            parent = dict(row)
            if parent["status"] != "running" or int(parent["attempt"]) != attempt:
                return True
            ctx = self._ctx(wc, run_id)
            checkpoint = ctx["checkpoint"]
            pending = checkpoint.get("pending") or []
            fx: dict[str, list[Any]] = {"flags": []}
            awaiting_approval = False
            awaiting_children = False
            for item in pending:
                if item.get("result") is not None:
                    continue
                name = item.get("name")
                if name == "delegate":
                    state = self._process_delegate(wc, ctx, item, fx)
                    if state == "awaiting_children":
                        awaiting_children = True
                elif name == "send_message":
                    self._process_send_message(wc, ctx, item)
                elif name == "topic_update":
                    self._process_topic_update(wc, ctx, item)
                else:
                    state = self._process_regular_tool(wc, ctx, item, fx, pre)
                    if state == "awaiting_approval":
                        awaiting_approval = True
            self._apply_flag_fx(wc, ctx["run"], fx)
            now = now_iso()
            new_active = active_base + elapsed_ms()
            if awaiting_approval:
                cp_json = jdump(checkpoint)
                cur = wc.execute(
                    "UPDATE runs SET status = 'waiting_approval', checkpoint = ?, active_ms = ?, updated_at = ? WHERE id = ? AND attempt = ? AND status = 'running'",
                    (cp_json, new_active, now, run_id, attempt),
                )
                if cur.rowcount == 1:
                    aids = [it.get("approval_id") for it in pending if it.get("result") is None and it.get("approval_id")]
                    append_event(wc, parent["session_id"], "run.status", {"run_id": run_id, "status": "waiting_approval", "approval_ids": [a for a in aids if a]}, run_id=run_id)
                return True
            if awaiting_children:
                cp_json = jdump(checkpoint)
                cur = wc.execute(
                    "UPDATE runs SET status = 'waiting_children', checkpoint = ?, active_ms = ?, updated_at = ? WHERE id = ? AND attempt = ? AND status = 'running'",
                    (cp_json, new_active, now, run_id, attempt),
                )
                if cur.rowcount == 1:
                    kids = [it.get("child_run_id") for it in pending if it.get("result") is None and it.get("child_run_id")]
                    append_event(wc, parent["session_id"], "run.status", {"run_id": run_id, "status": "waiting_children", "child_run_ids": kids}, run_id=run_id)
                return True
            # All pending resolved: append tool messages and continue the loop.
            messages = checkpoint.setdefault("messages", [])
            for item in pending:
                res = item["result"]
                messages.append(
                    {
                        "role": "tool",
                        "tool_call_id": item["id"],
                        "name": item["name"],
                        "content": res["content"],
                        "is_error": bool(res.get("is_error")),
                    }
                )
            checkpoint["pending"] = []
            cur = wc.execute(
                "UPDATE runs SET checkpoint = ?, updated_at = ? WHERE id = ? AND attempt = ? AND status = 'running'",
                (jdump(checkpoint), now, run_id, attempt),
            )
            if cur.rowcount != 1:
                return True
        self._failpoint("after_tool_batch")
        return False

    # -------------------------------------------------------- tool helpers
    def _apply_flag_fx(self, conn: Any, run: dict[str, Any], fx: dict[str, list[Any]]) -> None:
        if not fx["flags"]:
            return
        row = conn.execute("SELECT flags FROM runs WHERE id = ?", (run["id"],)).fetchone()
        existing = jload(row["flags"], []) if row else []
        merged = list(existing)
        seen = {(f.get("pattern"), f.get("excerpt", "")[:60]) for f in merged}
        for source, flags in fx["flags"]:
            added = []
            for f in flags:
                key = (f.get("pattern"), (f.get("excerpt") or "")[:60])
                if key in seen:
                    continue
                seen.add(key)
                entry = {"pattern": f.get("pattern"), "excerpt": f.get("excerpt"), "source": source}
                merged.append(entry)
                added.append(entry)
            if added:
                append_event(conn, run["session_id"], "run.flag", {"run_id": run["id"], "source": source, "flags": added}, run_id=run["id"])
        if len(merged) > len(existing):
            conn.execute("UPDATE runs SET flags = ?, updated_at = ? WHERE id = ?", (jdump(merged[:60]), now_iso(), run["id"]))

    def _set_error(self, conn: Any, ctx: dict[str, Any], item: dict[str, Any], kind: str, message: str, *, policy: bool = False) -> str:
        run = ctx["run"]
        content = jdump({"error": {"kind": kind, "message": message}})
        item["result"] = {"ok": False, "is_error": True, "content": content, "flags": []}
        if policy:
            append_event(conn, run["session_id"], "policy.denied", {"run_id": run["id"], "tool_call_id": item["id"], "tool": item.get("name"), "reason": message}, run_id=run["id"])
            append_audit(conn, f"agent:{ctx['agent']['name']}", "policy.denied", "run", run["id"], {"tool": item.get("name"), "reason": message[:300]}, session_id=run["session_id"])
        else:
            append_event(conn, run["session_id"], "tool.result", {"run_id": run["id"], "tool_call_id": item["id"], "tool": item.get("name"), "ok": False, "error": message[:300], "preview": message[:240], "flags": 0}, run_id=run["id"])
        return "resolved"

    def _process_regular_tool(self, conn: Any, ctx: dict[str, Any], item: dict[str, Any], fx: dict[str, list[Any]], pre: dict[str, dict[str, Any]] | None = None) -> str:
        run = ctx["run"]
        session_id = run["session_id"]
        name = item.get("name")
        raw_args = item.get("args") or {}
        if name not in ctx["run_tools"]:
            return self._set_error(conn, ctx, item, "policy_denied", f"tool {name!r} is not in this run's charter tools", policy=True)
        try:
            parsed = validate_tool_args(name, raw_args)
        except PolicyError as exc:
            return self._set_error(conn, ctx, item, "invalid_arguments", str(exc))
        args_dict = parsed.model_dump(exclude_none=True)
        req = approval_requirement(name, args_dict)
        if req is not None:
            args_hash = sha256_hex(canonical_json(raw_args))
            ap = conn.execute(
                "SELECT * FROM approvals WHERE run_id = ? AND tool_call_id = ? AND args_hash = ? ORDER BY created_at DESC LIMIT 1",
                (run["id"], item["id"], args_hash),
            ).fetchone()
            if ap is None:
                ap_id = make_id("apr")
                root_run_id = self._root_run_id(conn, run)
                conn.execute(
                    """INSERT INTO approvals (id, session_id, run_id, root_run_id, tool_call_id, tool_name, args_hash, request, status, created_at)
                       VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'pending', ?)""",
                    (ap_id, session_id, run["id"], root_run_id, item["id"], name, args_hash, jdump(req), now_iso()),
                )
                append_event(conn, session_id, "approval.requested", {"approval_id": ap_id, "run_id": run["id"], "tool": name, "summary": req.get("summary"), "path": req.get("path"), "reason": req.get("reason")}, run_id=run["id"])
                append_audit(conn, "system", "approval.requested", "approval", ap_id, {"run_id": run["id"], "tool": name, "path": req.get("path")}, session_id=session_id)
                item["approval_id"] = ap_id
                return "awaiting_approval"
            item["approval_id"] = ap["id"]
            if ap["status"] == "pending":
                return "awaiting_approval"
            if ap["status"] != "approved":
                reason_text = ap["decision_reason"] or ""
                return self._set_error(conn, ctx, item, f"approval_{ap['status']}", f"Owner did not approve this access ({ap['status']}): {reason_text or 'no reason given'}")
        if name == "write_artifact":
            return self._tool_write_artifact(conn, ctx, item, parsed, fx)
        entry = (pre or {}).get(item["id"])
        if entry is not None:
            if entry.get("timeout"):
                return self._set_error(conn, ctx, item, "tool_error", f"{name} timed out after {self.READ_TOOL_TIMEOUT_S:.0f}s while reading the workspace")
            if "policy_error" in entry:
                return self._set_error(conn, ctx, item, "policy_denied", str(entry["policy_error"]), policy=True)
            if "error" in entry:
                exc = entry["error"]
                return self._set_error(conn, ctx, item, "tool_error", f"{exc.__class__.__name__}: {exc}")
            result = entry["result"]
        else:
            # Fallback for items that skipped pre-computation (e.g. state changed between phases).
            try:
                result = execute_read_tool(name, parsed, self.config.workspace.as_posix(), ctx["scope_paths"])
            except (PolicyError, JailError) as exc:
                return self._set_error(conn, ctx, item, "policy_denied", str(exc), policy=True)
            except Exception as exc:
                return self._set_error(conn, ctx, item, "tool_error", f"{exc.__class__.__name__}: {exc}")
        for ev in result.evidence:
            evidence_add(conn, run["id"], session_id, ev)
        wrapped, _nonce, flags = wrap_untrusted(f"tool:{name}", result.content)
        sensitive_read = False
        if name == "read_file":
            try:
                sensitive_read = is_sensitive_path(normalize_rel_path(str(args_dict.get("path", ""))))
            except PolicyError:
                sensitive_read = False
        if sensitive_read and flags:
            # Never let an injection excerpt quote a secret value into run flags, which
            # are propagated to parents and shown in summaries.
            flags = [{"pattern": f["pattern"], "excerpt": "[redacted: sensitive file content]"} for f in flags]
        append_event(
            conn, session_id, "tool.result",
            {"run_id": run["id"], "tool_call_id": item["id"], "tool": name, "ok": True, "preview": truncate(result.content, 260), "flags": len(flags), "evidence_count": len(result.evidence)},
            run_id=run["id"],
        )
        append_audit(conn, f"agent:{ctx['agent']['name']}", "tool.called", "run", run["id"], {"tool": name, "ok": True, "path": args_dict.get("path"), "flags": len(flags)}, session_id=session_id)
        if flags:
            fx["flags"].append((f"tool:{name}", flags))
        item["result"] = {"ok": True, "is_error": False, "content": wrapped, "flags": flags}
        return "resolved"

    def _tool_write_artifact(self, conn: Any, ctx: dict[str, Any], item: dict[str, Any], parsed: WriteArtifactArgs, fx: dict[str, list[Any]]) -> str:
        run = ctx["run"]
        session_id = run["session_id"]
        try:
            name = validate_artifact_name(parsed.name)
        except PolicyError as exc:
            return self._set_error(conn, ctx, item, "invalid_arguments", str(exc))
        mime = parsed.mime if parsed.mime in ARTIFACT_MIME_TYPES else None
        if mime is None:
            return self._set_error(conn, ctx, item, "invalid_arguments", f"mime must be one of {', '.join(ARTIFACT_MIME_TYPES)}")
        data = parsed.content.encode("utf-8")
        if len(data) > MAX_ARTIFACT_BYTES:
            return self._set_error(conn, ctx, item, "invalid_arguments", f"artifact content exceeds {MAX_ARTIFACT_BYTES} bytes")
        existing = conn.execute("SELECT * FROM artifacts WHERE run_id = ? AND tool_call_id = ?", (run["id"], item["id"])).fetchone()
        if existing is not None:
            meta = {"artifact_id": existing["id"], "name": existing["name"], "sha256": existing["sha256"], "size_bytes": existing["size_bytes"]}
            item["result"] = {"ok": True, "is_error": False, "content": jdump(meta), "flags": []}
            return "resolved"
        art_id = make_id("art")
        digest = sha256_hex(data)
        now = now_iso()
        conn.execute(
            """INSERT INTO artifacts (id, session_id, run_id, agent_id, tool_call_id, name, mime, sha256, size_bytes, content, created_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (art_id, session_id, run["id"], run["agent_id"], item["id"], name, mime, digest, len(data), data, now),
        )
        fts_add(conn, "artifact", art_id, run["agent_id"], session_id, name, parsed.content[:65536])
        append_event(conn, session_id, "artifact.created", {"run_id": run["id"], "artifact_id": art_id, "name": name, "mime": mime, "sha256": digest, "size_bytes": len(data)}, run_id=run["id"])
        append_audit(conn, f"agent:{ctx['agent']['name']}", "artifact.created", "artifact", art_id, {"run_id": run["id"], "name": name, "sha256": digest, "size_bytes": len(data)}, session_id=session_id)
        meta = {"artifact_id": art_id, "name": name, "sha256": digest, "size_bytes": len(data)}
        item["result"] = {"ok": True, "is_error": False, "content": jdump(meta), "flags": []}
        return "resolved"

    def _process_send_message(self, conn: Any, ctx: dict[str, Any], item: dict[str, Any]) -> str:
        run = ctx["run"]
        try:
            parsed = validate_tool_args("send_message", item.get("args") or {})
        except PolicyError as exc:
            return self._set_error(conn, ctx, item, "invalid_arguments", str(exc))
        assert isinstance(parsed, SendMessageArgs)
        messaging = ctx["charter"].get("messaging") or {}
        allow = messaging.get("allow") or []
        if "send_message" not in ctx["run_tools"] or parsed.to not in allow:
            return self._set_error(conn, ctx, item, "policy_denied", f"recipient {parsed.to!r} is not in this agent's messaging allowlist", policy=True)
        if parsed.to == ctx["agent"]["name"]:
            return self._set_error(conn, ctx, item, "policy_denied", "an agent cannot message itself", policy=True)
        session = ctx["session"]
        hop = int(session.get("chain_hop") or 0) + 1
        max_hops = min(int(messaging.get("max_hops", 2)), 5)
        if hop > max_hops:
            return self._set_error(conn, ctx, item, "policy_denied", f"message chain hop limit reached (max_hops={max_hops}); finish and summarize instead of forwarding further", policy=True)
        chain_id = session.get("chain_id") or session["id"]
        max_chain_messages = min(int(messaging.get("max_chain_messages", 4)), 20)
        used = conn.execute("SELECT COUNT(*) AS n FROM messages WHERE chain_id = ?", (chain_id,)).fetchone()["n"]
        if used + 1 > max_chain_messages:
            return self._set_error(conn, ctx, item, "policy_denied", f"message chain limit reached ({max_chain_messages} agent messages); finish and summarize instead of forwarding further", policy=True)
        target = conn.execute("SELECT * FROM agents WHERE name = ?", (parsed.to,)).fetchone()
        if target is None:
            return self._set_error(conn, ctx, item, "policy_denied", f"recipient agent {parsed.to!r} does not exist", policy=True)
        msg_id = self.service._insert_message(
            conn,
            agent_id=target["id"],
            sender_kind="agent",
            sender_agent_id=run["agent_id"],
            subject=parsed.subject or f"Message from {ctx['agent']['name']}",
            body=parsed.body,
            status="queued",
            source_run_id=run["id"],
            chain_id=chain_id,
            chain_hop=hop,
        )
        append_event(conn, run["session_id"], "message.sent", {"run_id": run["id"], "message_id": msg_id, "to": parsed.to, "subject": parsed.subject or "", "preview": truncate(parsed.body, 200), "chain_hop": hop}, run_id=run["id"])
        append_audit(conn, f"agent:{ctx['agent']['name']}", "message.created", "message", msg_id, {"to": parsed.to, "from_agent": ctx["agent"]["name"], "chain_id": chain_id, "chain_hop": hop}, session_id=run["session_id"])
        item["result"] = {"ok": True, "is_error": False, "content": jdump({"message_id": msg_id, "to": parsed.to, "status": "queued"}), "flags": []}
        return "resolved"

    def _process_topic_update(self, conn: Any, ctx: dict[str, Any], item: dict[str, Any]) -> str:
        run = ctx["run"]
        if "topic_update" not in ctx["run_tools"]:
            return self._set_error(conn, ctx, item, "policy_denied", "tool 'topic_update' is not in this run's charter tools", policy=True)
        try:
            parsed = validate_tool_args("topic_update", item.get("args") or {})
        except PolicyError as exc:
            return self._set_error(conn, ctx, item, "invalid_arguments", str(exc))
        payload = parsed.model_dump(exclude_none=True)
        topic_id = str(payload.pop("topic_id"))
        try:
            result = self.topics.agent_update(topic_id, ctx["agent"]["name"], payload)
        except TopicPolicyError as exc:
            return self._set_error(conn, ctx, item, "policy_denied", str(exc), policy=True)
        except Conflict as exc:
            return self._set_error(conn, ctx, item, "topic_conflict", str(exc))
        except (BadRequest, NotFound) as exc:
            return self._set_error(conn, ctx, item, "topic_error", str(exc))
        append_event(
            conn,
            run["session_id"],
            "topic.updated",
            {"run_id": run["id"], "agent": ctx["agent"]["name"], **result},
            run_id=run["id"],
        )
        item["result"] = {"ok": True, "is_error": False, "content": jdump(result), "flags": []}
        return "resolved"

    def _root_run_id(self, conn: Any, run: dict[str, Any]) -> str:
        cur = run
        for _ in range(10):
            if not cur.get("parent_run_id"):
                return cur["id"]
            row = conn.execute("SELECT * FROM runs WHERE id = ?", (cur["parent_run_id"],)).fetchone()
            if row is None:
                return cur["id"]
            cur = dict(row)
        return cur["id"]

    def _process_delegate(self, conn: Any, ctx: dict[str, Any], item: dict[str, Any], fx: dict[str, list[Any]]) -> str:
        run = ctx["run"]
        charter = ctx["charter"]
        session = ctx["session"]
        raw = item.get("args") or {}
        if not isinstance(raw, dict):
            return self._set_error(conn, ctx, item, "invalid_arguments", "delegate arguments must be an object")
        role = raw.get("role")
        allowed_roles = (charter.get("delegates") or {}).get("roles") or []
        existing_child = conn.execute(
            "SELECT * FROM runs WHERE parent_run_id = ? AND parent_tool_call_id = ?", (run["id"], item["id"])
        ).fetchone()
        if existing_child is not None:
            item["child_run_id"] = existing_child["id"]
            if existing_child["status"] in TERMINAL_STATUSES:
                self._resolve_delegate_item(conn, run, item, fx)
                return "resolved"
            return "awaiting_children"
        if not isinstance(role, str) or role not in allowed_roles:
            return self._set_error(conn, ctx, item, "policy_denied", f"role {role!r} is not allowed by this agent's charter (allowed: {', '.join(allowed_roles) or 'none'})", policy=True)
        if role == ctx["agent"]["name"]:
            return self._set_error(conn, ctx, item, "policy_denied", "an agent cannot delegate to itself", policy=True)
        if int(run["depth"]) + 1 > int(session["max_depth"]):
            return self._set_error(conn, ctx, item, "policy_denied", f"delegation depth limit reached (max depth {session['max_depth']})", policy=True)
        child_agent = conn.execute("SELECT * FROM agents WHERE name = ?", (role,)).fetchone()
        if child_agent is None:
            return self._set_error(conn, ctx, item, "policy_denied", f"delegate role agent {role!r} does not exist", policy=True)
        if child_agent["status"] != "active":
            return self._set_error(conn, ctx, item, "policy_denied", f"delegate role agent {role!r} is paused", policy=True)
        brief, err = validate_brief(raw.get("brief"))
        if err or brief is None:
            return self._set_error(conn, ctx, item, "invalid_arguments", err or "invalid brief")
        try:
            child_paths = normalize_scope_paths(brief.scope.paths, ctx["scope_paths"])
        except PolicyError as exc:
            return self._set_error(conn, ctx, item, "invalid_arguments", f"invalid brief.scope.paths: {exc}")
        if not scope_is_subset(child_paths, ctx["scope_paths"]):
            return self._set_error(conn, ctx, item, "policy_denied", "brief.scope.paths must stay within the parent run's scope", policy=True)
        dispatched = conn.execute("SELECT COUNT(*) AS n FROM runs WHERE parent_run_id = ?", (run["id"],)).fetchone()["n"]
        max_dispatches = int((charter.get("delegates") or {}).get("max_dispatches", 4))
        if dispatched >= max_dispatches:
            return self._set_error(conn, ctx, item, "policy_denied", f"dispatch limit reached ({max_dispatches} children per run)", policy=True)
        child_charter_row = conn.execute(
            "SELECT * FROM charters WHERE agent_id = ? ORDER BY version DESC LIMIT 1", (child_agent["id"],)
        ).fetchone()
        if child_charter_row is None:
            return self._set_error(conn, ctx, item, "policy_denied", f"delegate role agent {role!r} has no charter", policy=True)
        child_charter = _charter_dict(child_charter_row)
        child_tools = [t for t in child_charter["tools"] if t in ctx["run_tools"] and t in BASE_TOOLS]
        child_depth = int(run["depth"]) + 1
        if "delegate" in child_tools and (child_depth >= int(session["max_depth"]) or not child_charter["delegates"].get("roles")):
            child_tools.remove("delegate")
        if "send_message" in child_tools and not child_charter["messaging"].get("allow"):
            child_tools.remove("send_message")
        child_id = make_id("run")
        now = now_iso()
        brief_dict = brief.model_dump()
        child_checkpoint = {
            "messages": [{"role": "user", "content": build_child_user_message(brief_dict)}],
            "pending": [],
            "turns": 0,
            "pending_call_id": None,
        }
        conn.execute(
            """INSERT INTO runs (id, session_id, agent_id, charter_id, parent_run_id, parent_tool_call_id, depth, kind, status, goal, brief, scope_paths, tools, checkpoint, created_at, updated_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, 'delegation', 'queued', ?, ?, ?, ?, ?, ?, ?)""",
            (
                child_id, run["session_id"], child_agent["id"], child_charter_row["id"], run["id"], item["id"], child_depth,
                brief.goal, jdump(brief_dict), jdump(child_paths), jdump(child_tools), jdump(child_checkpoint), now, now,
            ),
        )
        item["child_run_id"] = child_id
        append_event(conn, run["session_id"], "delegation.started", {"run_id": run["id"], "child_run_id": child_id, "role": role, "tool_call_id": item["id"], "depth": child_depth}, run_id=run["id"])
        append_event(conn, run["session_id"], "run.created", {"run_id": child_id, "agent": child_agent["name"], "agent_title": child_agent["title"], "kind": "delegation", "parent_run_id": run["id"], "depth": child_depth, "goal_preview": truncate(brief.goal, 160)}, run_id=child_id)
        append_audit(conn, f"agent:{ctx['agent']['name']}", "run.created", "run", child_id, {"session_id": run["session_id"], "agent": role, "kind": "delegation", "parent_run_id": run["id"], "depth": child_depth}, session_id=run["session_id"])
        return "awaiting_children"

    def _resolve_delegate_item(self, conn: Any, parent: dict[str, Any], item: dict[str, Any], fx: dict[str, list[Any]]) -> bool:
        child_row = conn.execute("SELECT * FROM runs WHERE id = ?", (item.get("child_run_id"),)).fetchone()
        if child_row is None:
            self._set_error(conn, {"run": parent, "agent": {"name": "system"}}, item, "tool_error", "delegated child run is missing")
            return True
        child = dict(child_row)
        if child["status"] not in TERMINAL_STATUSES:
            return False
        role_agent = conn.execute("SELECT name FROM agents WHERE id = ?", (child["agent_id"],)).fetchone()
        role_name = role_agent["name"] if role_agent else child["agent_id"]
        report = build_child_report(conn, child, role_name)
        report_json = jdump(report)
        wrapped, _nonce, scanner_flags = wrap_untrusted(f"delegate:{role_name}", report_json)
        report_flags = [f for f in report.get("flags", []) if isinstance(f, dict)]
        seen_patterns = {f.get("pattern") for f in report_flags}
        all_flags = [{**f, "source": f"delegate:{role_name}"} for f in report_flags]
        for f in scanner_flags:
            if f.get("pattern") in seen_patterns:
                continue
            seen_patterns.add(f.get("pattern"))
            all_flags.append({**f, "source": f"delegate:{role_name}:scan"})
        if all_flags:
            fx["flags"].append((f"delegate:{role_name}", all_flags))
        ok = child["status"] in ("completed", "partial")
        item["result"] = {"ok": ok, "is_error": not ok, "content": wrapped, "flags": scanner_flags}
        append_event(
            conn, parent["session_id"], "delegation.completed",
            {"run_id": parent["id"], "child_run_id": child["id"], "role": role_name, "status": child["status"], "termination_reason": child["termination_reason"], "evidence": len(report.get("evidence", [])), "cost_usd": round(float(child["cost_usd"]), 6), "flags": len(all_flags)},
            run_id=parent["id"],
        )
        return True

    # ----------------------------------------------------------- finalising
    def _finalize_tx(
        self,
        conn: Any,
        run: dict[str, Any],
        attempt: int,
        *,
        status: str,
        reason: str,
        summary: str | None = None,
        error: str | None = None,
        checkpoint: dict[str, Any] | None = None,
        active_ms: int | None = None,
    ) -> bool:
        if run["status"] in TERMINAL_STATUSES:
            return False
        cp = checkpoint if checkpoint is not None else self._load_checkpoint(run)
        if summary is None:
            summary = last_assistant_text(cp)
        summary = (summary or "").strip()[:12000]
        now = now_iso()
        cp_json = jdump(cp)
        active = int(active_ms if active_ms is not None else (run.get("active_ms") or 0))
        cur = conn.execute(
            """UPDATE runs SET status = ?, termination_reason = ?, summary = ?, error = ?, checkpoint = ?, active_ms = ?, ended_at = ?, updated_at = ?
               WHERE id = ? AND attempt = ? AND status NOT IN ('completed','partial','failed','cancelled')""",
            (status, reason, summary, error, cp_json, active, now, now, run["id"], attempt),
        )
        if cur.rowcount != 1:
            return False
        fresh = dict(conn.execute("SELECT * FROM runs WHERE id = ?", (run["id"],)).fetchone())
        agent = conn.execute("SELECT name, title FROM agents WHERE id = ?", (fresh["agent_id"],)).fetchone()
        agent_name = agent["name"] if agent else ""
        agent_title = agent["title"] if agent else ""
        session_id = fresh["session_id"]
        is_root = fresh["parent_run_id"] is None
        body_for_index = summary or error or f"[{status}] {reason}"
        fts_add(conn, "report", fresh["id"], fresh["agent_id"], session_id, truncate(fresh["goal"], 200), body_for_index[:65536])
        if is_root:
            session_status = {"completed": "completed", "partial": "completed", "failed": "failed", "cancelled": "cancelled"}.get(status, "completed")
            conn.execute("UPDATE sessions SET status = ?, updated_at = ? WHERE id = ?", (session_status, now, session_id))
            msg_status = {"completed": "answered", "partial": "answered", "failed": "failed", "cancelled": "cancelled"}.get(status, "answered")
            src = conn.execute("SELECT * FROM messages WHERE id = ?", (fresh["message_id"],)).fetchone() if fresh["message_id"] else None
            if src is not None:
                # Channel-origin assignments turn their final answer into an outbox reply (policy permitting).
                try:
                    self.channels.on_root_finalized(conn, fresh, dict(src), status, summary)
                except Exception:  # pragma: no cover - outbound bookkeeping must not break finalisation
                    log.exception("channel outbox handoff failed for run %s", fresh["id"])
                if src["origin"] == "gateway":
                    try:
                        record_thread_turn(
                            conn,
                            fresh["agent_id"],
                            src["origin_ref"],
                            fresh["id"],
                            ok=status in ("completed", "partial"),
                            summary=summary,
                        )
                    except Exception:  # pragma: no cover - memory bookkeeping must not break finalisation
                        log.exception("gateway thread bookkeeping failed for run %s", fresh["id"])
                conn.execute("UPDATE messages SET status = ?, answered_at = ? WHERE id = ?", (msg_status, now, src["id"]))
                reply_body = summary or f"[{status}] {reason}" + (f": {error}" if error else "")
                reply_id = make_id("msg")
                conn.execute(
                    """INSERT INTO messages (id, agent_id, sender_kind, sender_agent_id, reply_to, subject, body, status, run_id, created_at, delivered_at, answered_at)
                       VALUES (?, ?, 'agent', ?, ?, ?, ?, 'answered', ?, ?, ?, ?)""",
                    (reply_id, fresh["agent_id"], fresh["agent_id"], src["id"], f"Re: {src['subject'] or 'Assignment'}"[:200], reply_body[:12000], fresh["id"], now, now, now),
                )
                fts_add(conn, "message", reply_id, fresh["agent_id"], session_id, f"Re: {src['subject'] or 'Assignment'}"[:200], reply_body[:65536])
                conn.execute("UPDATE runs SET reply_message_id = ? WHERE id = ?", (reply_id, fresh["id"]))
        append_event(
            conn, session_id, "run.finished",
            {
                "run_id": fresh["id"],
                "agent": agent_name,
                "agent_title": agent_title,
                "status": status,
                "termination_reason": reason,
                "summary_preview": truncate(summary or error or "", 500),
                "cost_usd": round(float(fresh["cost_usd"]), 6),
                "turns": fresh["turns"],
                "error": error,
            },
            run_id=fresh["id"],
        )
        append_audit(
            conn, "system", "run.finished", "run", fresh["id"],
            {"status": status, "reason": reason, "agent": agent_name, "cost_usd": round(float(fresh["cost_usd"]), 6), "turns": fresh["turns"]},
            session_id=session_id,
        )
        return True

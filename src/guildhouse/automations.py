"""Schedules and triggers: durable, idempotent ways to wake agents.

- Schedules fire a cron occurrence into the message queue. Each occurrence has a unique
  ``occurrence_key`` (``schedule:<id>:<scheduled_at>``) so a crash between inserting the
  message and advancing the schedule cannot duplicate or skip work. Missed runs coalesce
  into one catch-up occurrence.
- Webhook triggers accept an HMAC-signed JSON payload; conditions must match, and
  ``X-Guildhouse-Delivery`` (or the payload hash) deduplicates retries.
- GitHub pull-request and workflow-run triggers are polled by the runtime. The first poll
  records a baseline instead of firing for existing items, so creating a trigger never
  floods the office; set ``fire_on_first_poll: true`` to override.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import re
import secrets
import sqlite3
from datetime import UTC, datetime
from typing import Any
from zoneinfo import ZoneInfo

from croniter import croniter

from .audit import append_audit
from .db import Database
from .service import BadRequest, Conflict, NotFound, fts_add
from .util import jdump, jload, make_id, now_iso, truncate

TRIGGER_KINDS = ("webhook", "github_pull_request", "github_workflow_run")
MAX_WEBHOOK_BODY = 64 * 1024
GITHUB_API_DEFAULT = "https://api.github.com"
WORKFLOW_CONCLUSIONS = ("success", "failure", "cancelled", "skipped", "timed_out", "action_required", "neutral", "stale", "startup_failure")
REPO_RE = re.compile(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$")
ENV_RE = re.compile(r"^[A-Z][A-Z0-9_]{1,60}$")
COND_PATH_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_.]{0,119}$")
_PLACEHOLDER_RE = re.compile(r"\{([A-Za-z_][A-Za-z0-9_.]*)\}")


class WebhookAuthError(Exception):
    """Missing or invalid webhook signature."""


# ---------------------------------------------------------------- cron helpers


def _parse_utc(value: str) -> datetime:
    return datetime.fromisoformat(value.replace("Z", "+00:00")).astimezone(UTC)


def normalize_cron(cron: Any, tz_name: Any) -> tuple[str, str]:
    if not isinstance(cron, str) or not isinstance(tz_name, str):
        raise BadRequest("cron and timezone must be strings")
    expr = " ".join(cron.split())
    if not expr or len(expr) > 120:
        raise BadRequest("cron expression must be 1-120 characters")
    if not croniter.is_valid(expr):
        raise BadRequest(f"invalid cron expression: {expr!r}")
    tz_name = tz_name.strip()
    try:
        ZoneInfo(tz_name)
    except Exception as exc:  # ZoneInfoNotFoundError / ValueError
        raise BadRequest(f"unknown timezone {tz_name!r} (use IANA names such as UTC, Asia/Shanghai)") from exc
    return expr, tz_name


def next_run_after(cron: str, tz_name: str, after_utc_iso: str) -> str:
    tz = ZoneInfo(tz_name)
    base = _parse_utc(after_utc_iso).astimezone(tz)
    try:
        nxt = croniter(cron, base).get_next(datetime)
    except Exception as exc:  # CroniterBadDateError etc.
        raise BadRequest(f"cron expression has no upcoming run: {exc}") from exc
    return nxt.astimezone(UTC).isoformat(timespec="milliseconds").replace("+00:00", "Z")


# ------------------------------------------------------- webhook helpers / tmpl


def sign_body(secret: str, body: bytes) -> str:
    return "sha256=" + hmac.new(secret.encode("utf-8"), body, hashlib.sha256).hexdigest()


def verify_signature(secret: str, body: bytes, header: str | None) -> bool:
    if not header or not header.strip():
        return False
    return hmac.compare_digest(sign_body(secret, body), header.strip())


def _flatten(data: Any, prefix: str = "", out: dict[str, Any] | None = None, depth: int = 0) -> dict[str, Any]:
    out = {} if out is None else out
    if depth > 5 or len(out) > 400:
        return out
    if isinstance(data, dict):
        for key, value in data.items():
            name = f"{prefix}.{key}" if prefix else str(key)
            out[name] = value if not isinstance(value, (dict, list)) else json.dumps(value, ensure_ascii=False)[:2000]
            _flatten(value, name, out, depth + 1)
    return out


def render_prompt(template: str, context: dict[str, Any]) -> str:
    flat = _flatten(context)
    flat["payload"] = json.dumps(context.get("payload", context), ensure_ascii=False)

    def repl(match: re.Match[str]) -> str:
        value = flat.get(match.group(1))
        if value is None or isinstance(value, (dict, list)):
            return match.group(0)
        return str(value)

    return truncate(_PLACEHOLDER_RE.sub(repl, template), 8000)


def _get_path(payload: Any, path: str) -> Any:
    cur = payload
    for part in path.split("."):
        if isinstance(cur, dict) and part in cur:
            cur = cur[part]
        else:
            return None
    return cur


def evaluate_conditions(conditions: list[dict[str, Any]] | None, payload: dict[str, Any]) -> bool:
    for cond in conditions or []:
        actual = _get_path(payload, cond["path"])
        if "equals" in cond and actual != cond["equals"]:
            return False
        if "in" in cond and actual not in cond["in"]:
            return False
        if "exists" in cond and (actual is not None) != bool(cond["exists"]):
            return False
    return True


def _clean_conditions(raw: Any) -> list[dict[str, Any]]:
    if raw is None:
        return []
    if not isinstance(raw, list) or len(raw) > 10:
        raise BadRequest("conditions must be a list of at most 10 entries")
    cleaned: list[dict[str, Any]] = []
    for cond in raw:
        if not isinstance(cond, dict):
            raise BadRequest("each condition must be an object")
        unknown = set(cond) - {"path", "equals", "in", "exists"}
        if unknown:
            raise BadRequest(f"unknown condition key(s): {', '.join(sorted(unknown))}")
        path = cond.get("path")
        if not isinstance(path, str) or not COND_PATH_RE.match(path):
            raise BadRequest("condition.path must be a dotted field path")
        ops = [k for k in ("equals", "in", "exists") if k in cond]
        if not ops:
            raise BadRequest("each condition needs equals, in or exists")
        entry: dict[str, Any] = {"path": path}
        if "equals" in cond:
            entry["equals"] = cond["equals"]
        if "in" in cond:
            if not isinstance(cond["in"], list) or len(cond["in"]) > 20:
                raise BadRequest("condition.in must be a list of up to 20 values")
            entry["in"] = cond["in"]
        if "exists" in cond:
            entry["exists"] = bool(cond["exists"])
        cleaned.append(entry)
    return cleaned


def enqueue_occurrence(
    conn: sqlite3.Connection,
    *,
    agent_id: str,
    subject: str,
    body: str,
    origin: str,
    origin_ref: str | None = None,
    occurrence_key: str | None = None,
    budget_cap_usd: float | None = None,
) -> tuple[str, bool]:
    """Insert a queued message for an occurrence. Returns (message_id, created)."""
    if occurrence_key:
        existing = conn.execute("SELECT id FROM messages WHERE occurrence_key = ?", (occurrence_key,)).fetchone()
        if existing is not None:
            return existing["id"], False
    msg_id = make_id("msg")
    now = now_iso()
    conn.execute(
        """INSERT INTO messages (id, agent_id, sender_kind, sender_agent_id, subject, body, status, created_at,
                                 origin, origin_ref, occurrence_key, budget_cap_usd)
           VALUES (?, ?, 'system', NULL, ?, ?, 'queued', ?, ?, ?, ?, ?)""",
        (msg_id, agent_id, subject[:200], body, now, origin, origin_ref, occurrence_key, budget_cap_usd),
    )
    fts_add(conn, "message", msg_id, agent_id, None, subject[:200] or "Message", body)
    return msg_id, True


# ----------------------------------------------------------------- the service


class AutomationService:
    def __init__(self, db: Database):
        self.db = db

    @staticmethod
    def _agent(conn: sqlite3.Connection, ref: Any) -> sqlite3.Row:
        if not isinstance(ref, str) or not ref.strip():
            raise BadRequest("agent reference must be a non-empty name or id")
        row = conn.execute("SELECT * FROM agents WHERE id = ? OR name = ?", (ref.strip(), ref.strip())).fetchone()
        if row is None:
            raise NotFound(f"agent {ref!r} not found")
        return row

    @staticmethod
    def _charter_cap(conn: sqlite3.Connection, agent_id: str) -> float:
        row = conn.execute("SELECT budget FROM charters WHERE agent_id = ? ORDER BY version DESC LIMIT 1", (agent_id,)).fetchone()
        return float((jload(row["budget"], {}) if row else {}).get("max_cost_usd", 2.0))

    def _validate_budget(self, conn: sqlite3.Connection, agent_id: str, value: Any) -> float | None:
        if value is None:
            return None
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise BadRequest("budget_usd must be a number or null")
        budget = float(value)
        if budget != budget or budget in (float("inf"), float("-inf")) or budget <= 0:
            raise BadRequest("budget_usd must be a finite positive number")
        cap = self._charter_cap(conn, agent_id)
        if budget > cap + 1e-9:
            raise BadRequest(f"budget_usd {budget} exceeds the agent's charter cap {cap}")
        return budget

    # ------------------------------------------------------------ schedules
    @staticmethod
    def _schedule_payload(row: sqlite3.Row) -> dict[str, Any]:
        return {
            "id": row["id"],
            "name": row["name"],
            "agent_id": row["agent_id"],
            "agent_name": row["agent_name"] if "agent_name" in row.keys() else "",
            "cron": row["cron"],
            "timezone": row["timezone"],
            "prompt": row["prompt"],
            "budget_usd": row["budget_usd"],
            "enabled": bool(row["enabled"]),
            "next_run_at": row["next_run_at"],
            "last_run_at": row["last_run_at"],
            "last_message_id": row["last_message_id"],
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
        }

    _SCHEDULE_SELECT = """SELECT s.*, a.name AS agent_name FROM schedules s JOIN agents a ON a.id = s.agent_id"""

    def list_schedules(self) -> list[dict[str, Any]]:
        rows = self.db.read().execute(self._SCHEDULE_SELECT + " ORDER BY s.created_at DESC").fetchall()
        return [self._schedule_payload(r) for r in rows]

    def get_schedule(self, schedule_id: str) -> dict[str, Any]:
        row = self.db.read().execute(self._SCHEDULE_SELECT + " WHERE s.id = ?", (schedule_id,)).fetchone()
        if row is None:
            raise NotFound(f"schedule {schedule_id!r} not found")
        return self._schedule_payload(row)

    @staticmethod
    def _clean_name(value: Any) -> str:
        name = str(value or "").strip()
        if len(name) < 2 or len(name) > 80:
            raise BadRequest("name must be 2-80 characters")
        return name

    @staticmethod
    def _clean_prompt(value: Any) -> str:
        if not isinstance(value, str):
            raise BadRequest("prompt must be a string")
        prompt = value.strip()
        if len(prompt) < 8 or len(prompt) > 8000:
            raise BadRequest("prompt must be 8-8000 characters")
        return prompt

    def create_schedule(self, data: dict[str, Any]) -> dict[str, Any]:
        name = self._clean_name(data.get("name"))
        prompt = self._clean_prompt(data.get("prompt"))
        cron, tz = normalize_cron(data.get("cron"), data.get("timezone") or "UTC")
        now = now_iso()
        next_run = next_run_after(cron, tz, now)
        with self.db.write() as conn:
            agent = self._agent(conn, data.get("agent"))
            budget = self._validate_budget(conn, agent["id"], data.get("budget_usd"))
            sid = make_id("sch")
            conn.execute(
                """INSERT INTO schedules (id, name, agent_id, cron, timezone, prompt, budget_usd, enabled, next_run_at, created_at, updated_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, 1, ?, ?, ?)""",
                (sid, name, agent["id"], cron, tz, prompt, budget, next_run, now, now),
            )
            append_audit(conn, "owner", "schedule.created", "schedule", sid, {"name": name, "agent": agent["name"], "cron": cron, "timezone": tz, "next_run_at": next_run})
            return self.get_schedule(sid)

    def update_schedule(self, schedule_id: str, data: dict[str, Any]) -> dict[str, Any]:
        with self.db.write() as conn:
            row = conn.execute("SELECT * FROM schedules WHERE id = ?", (schedule_id,)).fetchone()
            if row is None:
                raise NotFound(f"schedule {schedule_id!r} not found")
            name = self._clean_name(data["name"]) if "name" in data else row["name"]
            prompt = self._clean_prompt(data["prompt"]) if "prompt" in data else row["prompt"]
            cron = row["cron"]
            tz = row["timezone"]
            if "cron" in data or "timezone" in data:
                cron, tz = normalize_cron(data.get("cron", row["cron"]), data.get("timezone", row["timezone"]))
            budget = self._validate_budget(conn, row["agent_id"], data["budget_usd"]) if "budget_usd" in data else row["budget_usd"]
            enabled = int(bool(data["enabled"])) if "enabled" in data else int(row["enabled"])
            now = now_iso()
            next_run = row["next_run_at"]
            if (cron != row["cron"] or tz != row["timezone"] or (enabled == 1 and not row["enabled"])):
                next_run = next_run_after(cron, tz, now)
            conn.execute(
                "UPDATE schedules SET name = ?, cron = ?, timezone = ?, prompt = ?, budget_usd = ?, enabled = ?, next_run_at = ?, updated_at = ? WHERE id = ?",
                (name, cron, tz, prompt, budget, enabled, next_run, now, schedule_id),
            )
            append_audit(conn, "owner", "schedule.updated", "schedule", schedule_id, {"name": name, "enabled": bool(enabled), "cron": cron, "timezone": tz, "next_run_at": next_run})
            return self.get_schedule(schedule_id)

    def delete_schedule(self, schedule_id: str) -> dict[str, Any]:
        with self.db.write() as conn:
            row = conn.execute("SELECT * FROM schedules WHERE id = ?", (schedule_id,)).fetchone()
            if row is None:
                raise NotFound(f"schedule {schedule_id!r} not found")
            conn.execute("DELETE FROM schedules WHERE id = ?", (schedule_id,))
            append_audit(conn, "owner", "schedule.deleted", "schedule", schedule_id, {"name": row["name"]})
            return {"removed": schedule_id}

    def run_schedule_now(self, schedule_id: str) -> dict[str, Any]:
        now = now_iso()
        with self.db.write() as conn:
            row = conn.execute(self._SCHEDULE_SELECT + " WHERE s.id = ?", (schedule_id,)).fetchone()
            if row is None:
                raise NotFound(f"schedule {schedule_id!r} not found")
            occurrence = f"schedule:{schedule_id}:manual:{make_id('occ')}"
            msg_id, _ = enqueue_occurrence(
                conn,
                agent_id=row["agent_id"],
                subject=f"Schedule: {row['name']}",
                body=row["prompt"],
                origin="schedule",
                origin_ref=schedule_id,
                occurrence_key=occurrence,
                budget_cap_usd=row["budget_usd"],
            )
            conn.execute("UPDATE schedules SET last_run_at = ?, last_message_id = ?, updated_at = ? WHERE id = ?", (now, msg_id, now, schedule_id))
            append_audit(conn, "owner", "schedule.fired", "schedule", schedule_id, {"manual": True, "agent": row["agent_name"], "message_id": msg_id})
            return {"schedule": self.get_schedule(schedule_id), "message_id": msg_id}

    def fire_due_schedules(self, now: str | None = None) -> list[str]:
        """Fire every due schedule once, idempotently on (schedule_id, scheduled_at)."""
        now = now or now_iso()
        fired: list[str] = []
        with self.db.write() as conn:
            due = conn.execute(
                self._SCHEDULE_SELECT + " WHERE s.enabled = 1 AND s.next_run_at <= ? ORDER BY s.next_run_at ASC LIMIT 50",
                (now,),
            ).fetchall()
            for row in due:
                scheduled = row["next_run_at"]
                occurrence = f"schedule:{row['id']}:{scheduled}"
                msg_id, created = enqueue_occurrence(
                    conn,
                    agent_id=row["agent_id"],
                    subject=f"Schedule: {row['name']}",
                    body=row["prompt"],
                    origin="schedule",
                    origin_ref=row["id"],
                    occurrence_key=occurrence,
                    budget_cap_usd=row["budget_usd"],
                )
                # Coalesce missed occurrences: next run is strictly after max(now, scheduled).
                after = max(now, scheduled)
                try:
                    nxt = next_run_after(row["cron"], row["timezone"], after)
                    disabled = int(row["enabled"])
                except BadRequest:
                    nxt = after
                    disabled = 0
                conn.execute(
                    "UPDATE schedules SET next_run_at = ?, enabled = ?, last_message_id = ?, last_run_at = ?, updated_at = ? WHERE id = ?",
                    (nxt, disabled, msg_id, scheduled if created else None, now, row["id"]),
                )
                if created:
                    append_audit(conn, "system", "schedule.fired", "schedule", row["id"], {"agent": row["agent_name"], "scheduled_at": scheduled, "message_id": msg_id, "next_run_at": nxt})
                    fired.append(msg_id)
        return fired

    # ------------------------------------------------------------- triggers
    @staticmethod
    def _trigger_payload(row: sqlite3.Row, *, include_secret: bool = True) -> dict[str, Any]:
        out = {
            "id": row["id"],
            "name": row["name"],
            "agent_id": row["agent_id"],
            "agent_name": row["agent_name"] if "agent_name" in row.keys() else "",
            "kind": row["kind"],
            "config": jload(row["config"], {}),
            "prompt_template": row["prompt_template"],
            "enabled": bool(row["enabled"]),
            "one_shot": bool(row["one_shot"]),
            "state": jload(row["state"], {}),
            "last_fired_at": row["last_fired_at"],
            "fire_count": row["fire_count"],
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
            "webhook_path": f"/api/v1/hooks/{row['id']}",
        }
        if include_secret:
            out["secret"] = row["secret"]
        return out

    _TRIGGER_SELECT = """SELECT t.*, a.name AS agent_name FROM triggers t JOIN agents a ON a.id = t.agent_id"""

    def list_triggers(self) -> list[dict[str, Any]]:
        rows = self.db.read().execute(self._TRIGGER_SELECT + " ORDER BY t.created_at DESC").fetchall()
        return [self._trigger_payload(r) for r in rows]

    def get_trigger(self, trigger_id: str) -> dict[str, Any]:
        row = self.db.read().execute(self._TRIGGER_SELECT + " WHERE t.id = ?", (trigger_id,)).fetchone()
        if row is None:
            raise NotFound(f"trigger {trigger_id!r} not found")
        return self._trigger_payload(row)

    @staticmethod
    def _clean_github_common(config: dict[str, Any], allowed: set[str]) -> dict[str, Any]:
        unknown = set(config) - allowed
        if unknown:
            raise BadRequest(f"unknown trigger config key(s): {', '.join(sorted(unknown))}")
        repo = config.get("repo")
        if not isinstance(repo, str) or not REPO_RE.match(repo):
            raise BadRequest("config.repo must look like 'owner/name'")
        api_base = str(config.get("api_base") or GITHUB_API_DEFAULT).rstrip("/")
        if not (api_base.startswith("https://") or api_base.startswith("http://")):
            raise BadRequest("config.api_base must be an http(s) URL")
        interval = config.get("interval_s", 30)
        if isinstance(interval, bool) or not isinstance(interval, int) or not (1 <= interval <= 3600):
            raise BadRequest("config.interval_s must be an integer between 1 and 3600")
        token_env = str(config.get("token_env") or "GITHUB_TOKEN")
        if not ENV_RE.match(token_env):
            raise BadRequest("config.token_env must be an environment variable name like GITHUB_TOKEN")
        cleaned = {"repo": repo, "api_base": api_base, "interval_s": interval, "token_env": token_env, "fire_on_first_poll": bool(config.get("fire_on_first_poll", False))}
        return cleaned

    def _validate_trigger(self, kind: Any, config: Any, prompt_template: Any) -> tuple[str, dict[str, Any], str]:
        if kind not in TRIGGER_KINDS:
            raise BadRequest(f"kind must be one of {', '.join(TRIGGER_KINDS)}")
        if config is None:
            config = {}
        if not isinstance(config, dict):
            raise BadRequest("config must be an object")
        cleaned: dict[str, Any]
        if kind == "webhook":
            unknown = set(config) - {"conditions"}
            if unknown:
                raise BadRequest(f"unknown trigger config key(s): {', '.join(sorted(unknown))}")
            cleaned = {"conditions": _clean_conditions(config.get("conditions"))}
        elif kind == "github_pull_request":
            cleaned = self._clean_github_common(config, {"repo", "api_base", "interval_s", "base_branch", "label", "draft", "token_env", "fire_on_first_poll"})
            if "base_branch" in config:
                if not isinstance(config["base_branch"], str) or not config["base_branch"].strip() or len(config["base_branch"]) > 100:
                    raise BadRequest("config.base_branch must be a branch name")
                cleaned["base_branch"] = config["base_branch"].strip()
            if "label" in config:
                if not isinstance(config["label"], str) or not config["label"].strip() or len(config["label"]) > 100:
                    raise BadRequest("config.label must be a label name")
                cleaned["label"] = config["label"].strip()
            if "draft" in config:
                if not isinstance(config["draft"], bool):
                    raise BadRequest("config.draft must be a boolean")
                cleaned["draft"] = config["draft"]
        else:  # github_workflow_run
            cleaned = self._clean_github_common(config, {"repo", "api_base", "interval_s", "workflow", "conclusions", "branch", "token_env", "fire_on_first_poll"})
            if "workflow" in config:
                if not isinstance(config["workflow"], str) or not config["workflow"].strip() or len(config["workflow"]) > 150:
                    raise BadRequest("config.workflow must be a workflow name or path")
                cleaned["workflow"] = config["workflow"].strip()
            if "branch" in config:
                if not isinstance(config["branch"], str) or not config["branch"].strip() or len(config["branch"]) > 150:
                    raise BadRequest("config.branch must be a branch name")
                cleaned["branch"] = config["branch"].strip()
            conclusions = config.get("conclusions", ["failure"])
            if not isinstance(conclusions, list) or not conclusions or len(conclusions) > 10 or any(c not in WORKFLOW_CONCLUSIONS for c in conclusions):
                raise BadRequest(f"config.conclusions must be a non-empty list drawn from {', '.join(WORKFLOW_CONCLUSIONS)}")
            cleaned["conclusions"] = list(dict.fromkeys(conclusions))
        if not isinstance(prompt_template, str) or not prompt_template.strip() or len(prompt_template) > 8000:
            raise BadRequest("prompt_template must be 1-8000 characters")
        return kind, cleaned, prompt_template.strip()

    def create_trigger(self, data: dict[str, Any]) -> dict[str, Any]:
        name = self._clean_name(data.get("name"))
        kind, config, template = self._validate_trigger(data.get("kind"), data.get("config"), data.get("prompt_template"))
        one_shot = 1 if data.get("one_shot") else 0
        enabled = 0 if data.get("enabled") is False else 1
        with self.db.write() as conn:
            agent = self._agent(conn, data.get("agent"))
            tid = make_id("trg")
            secret = secrets.token_urlsafe(24)
            now = now_iso()
            conn.execute(
                """INSERT INTO triggers (id, name, agent_id, kind, config, secret, prompt_template, enabled, one_shot, state, created_at, updated_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, '{}', ?, ?)""",
                (tid, name, agent["id"], kind, jdump(config), secret, template, enabled, one_shot, now, now),
            )
            append_audit(conn, "owner", "trigger.created", "trigger", tid, {"name": name, "agent": agent["name"], "kind": kind, "config": config})
            return self.get_trigger(tid)

    def update_trigger(self, trigger_id: str, data: dict[str, Any]) -> dict[str, Any]:
        with self.db.write() as conn:
            row = conn.execute(self._TRIGGER_SELECT + " WHERE t.id = ?", (trigger_id,)).fetchone()
            if row is None:
                raise NotFound(f"trigger {trigger_id!r} not found")
            name = self._clean_name(data["name"]) if "name" in data else row["name"]
            kind, config, template = self._validate_trigger(
                row["kind"],
                data["config"] if "config" in data else jload(row["config"], {}),
                data["prompt_template"] if "prompt_template" in data else row["prompt_template"],
            )
            enabled = int(bool(data["enabled"])) if "enabled" in data else int(row["enabled"])
            one_shot = int(bool(data["one_shot"])) if "one_shot" in data else int(row["one_shot"])
            state = jload(row["state"], {})
            if "config" in data and jdump(config) != jdump(jload(row["config"], {})):
                state = {}
            conn.execute(
                "UPDATE triggers SET name = ?, config = ?, prompt_template = ?, enabled = ?, one_shot = ?, state = ?, updated_at = ? WHERE id = ?",
                (name, jdump(config), template, enabled, one_shot, jdump(state), now_iso(), trigger_id),
            )
            append_audit(conn, "owner", "trigger.updated", "trigger", trigger_id, {"name": name, "enabled": bool(enabled), "one_shot": bool(one_shot)})
            return self.get_trigger(trigger_id)

    def delete_trigger(self, trigger_id: str) -> dict[str, Any]:
        with self.db.write() as conn:
            row = conn.execute("SELECT * FROM triggers WHERE id = ?", (trigger_id,)).fetchone()
            if row is None:
                raise NotFound(f"trigger {trigger_id!r} not found")
            conn.execute("DELETE FROM triggers WHERE id = ?", (trigger_id,))
            append_audit(conn, "owner", "trigger.deleted", "trigger", trigger_id, {"name": row["name"]})
            return {"removed": trigger_id}

    def _fire_trigger_in_tx(self, conn: sqlite3.Connection, trigger: sqlite3.Row, *, context: dict[str, Any], occurrence_key: str) -> dict[str, Any]:
        prompt = render_prompt(trigger["prompt_template"], context)
        msg_id, created = enqueue_occurrence(
            conn,
            agent_id=trigger["agent_id"],
            subject=f"Trigger: {trigger['name']}",
            body=prompt,
            origin="trigger",
            origin_ref=trigger["id"],
            occurrence_key=occurrence_key,
        )
        now = now_iso()
        if created:
            conn.execute(
                "UPDATE triggers SET fire_count = fire_count + 1, last_fired_at = ?, updated_at = ?, enabled = CASE WHEN one_shot = 1 THEN 0 ELSE enabled END WHERE id = ?",
                (now, now, trigger["id"]),
            )
            append_audit(conn, "trigger", "trigger.fired", "trigger", trigger["id"], {"kind": trigger["kind"], "occurrence_key": occurrence_key, "message_id": msg_id, "preview": truncate(prompt, 160)})
        return {"fired": created, "duplicate": not created, "message_id": msg_id}

    def handle_webhook(self, trigger_id: str, raw_body: bytes, signature: str | None, delivery: str | None) -> dict[str, Any]:
        row = self.db.fetchone(self._TRIGGER_SELECT + " WHERE t.id = ?", (trigger_id,))
        if row is None or row["kind"] != "webhook":
            raise NotFound("webhook trigger not found")
        if not verify_signature(row["secret"], raw_body, signature):
            raise WebhookAuthError("invalid or missing X-Guildhouse-Signature (expected sha256=<hex hmac of the raw body>)")
        try:
            payload = json.loads(raw_body.decode("utf-8"))
        except (ValueError, UnicodeDecodeError) as exc:
            raise BadRequest("webhook body must be valid JSON") from exc
        if not isinstance(payload, dict):
            raise BadRequest("webhook JSON body must be an object")
        config = jload(row["config"], {})
        if not evaluate_conditions(config.get("conditions"), payload):
            return {"accepted": True, "matched": False, "fired": False}
        key_part = (delivery or "").strip()[:120] or hashlib.sha256(raw_body).hexdigest()[:32]
        occurrence = f"trigger:{trigger_id}:{key_part}"
        with self.db.write() as conn:
            fresh = conn.execute(self._TRIGGER_SELECT + " WHERE t.id = ?", (trigger_id,)).fetchone()
            if fresh is None or fresh["kind"] != "webhook":
                raise NotFound("webhook trigger not found")
            # Dedupe before the enabled check so a retry of an already-accepted delivery
            # (including on a one-shot trigger that disabled itself) is answered idempotently.
            existing = conn.execute("SELECT id FROM messages WHERE occurrence_key = ?", (occurrence,)).fetchone()
            if existing is not None:
                return {"accepted": True, "matched": True, "fired": False, "duplicate": True, "message_id": existing["id"]}
            if not fresh["enabled"]:
                raise Conflict("webhook trigger is disabled")
            result = self._fire_trigger_in_tx(conn, fresh, context=payload, occurrence_key=occurrence)
        return {"accepted": True, "matched": True, **result}

    # --------------------------------------------------- GitHub poller helpers
    def github_due(self, now: str | None = None) -> list[dict[str, Any]]:
        now = now or now_iso()
        # Filter due triggers in SQL (json_extract on state.next_poll_at) so the LIMIT
        # cannot starve newer triggers behind 20 old, not-yet-due ones.
        rows = self.db.read().execute(
            self._TRIGGER_SELECT
            + " WHERE t.enabled = 1 AND t.kind IN ('github_pull_request', 'github_workflow_run')"
            + " AND (json_extract(t.state, '$.next_poll_at') IS NULL OR json_extract(t.state, '$.next_poll_at') <= ?)"
            + " ORDER BY t.created_at ASC LIMIT 20",
            (now,),
        ).fetchall()
        return [self._trigger_payload(row) for row in rows]

    def apply_github_poll(self, trigger_id: str, events: list[dict[str, Any]], *, interval_s: int, error: str | None = None) -> dict[str, Any]:
        """Record poll results: baseline the first poll, then fire new/changed items."""
        from datetime import timedelta

        now_dt = _parse_utc(now_iso())
        next_poll = (now_dt + timedelta(seconds=interval_s if error is None else max(10, min(interval_s, 60)))).isoformat(timespec="milliseconds").replace("+00:00", "Z")
        fired = 0
        with self.db.write() as conn:
            row = conn.execute(self._TRIGGER_SELECT + " WHERE t.id = ?", (trigger_id,)).fetchone()
            if row is None:
                return {"fired": 0, "missing": True}
            if not row["enabled"]:
                # The owner disabled the trigger while its poll request was in flight.
                return {"fired": 0, "disabled": True}
            config = jload(row["config"], {})
            state = jload(row["state"], {})
            first_poll = "seen" not in state
            baseline_only = first_poll and not config.get("fire_on_first_poll", False)
            seen: dict[str, str] = dict(state.get("seen") or {})
            for event in events:
                key, marker = event["key"], event["marker"]
                if seen.get(key) == marker:
                    continue
                seen[key] = marker
                if baseline_only:
                    continue
                result = self._fire_trigger_in_tx(conn, row, context=event["context"], occurrence_key=f"trigger:{trigger_id}:{event['occurrence']}")
                if result["fired"]:
                    fired += 1
                    if row["one_shot"]:
                        # One-shot covers the whole poll batch: stop after the first fire.
                        break
            # Bound the seen map (insertion ordered) so state cannot grow without limit.
            while len(seen) > 300:
                seen.pop(next(iter(seen)))
            state["seen"] = seen
            state["last_poll_at"] = now_iso()
            state["next_poll_at"] = next_poll
            if error is not None:
                state["last_error"] = error[:300]
            else:
                state.pop("last_error", None)
            conn.execute("UPDATE triggers SET state = ?, updated_at = ? WHERE id = ?", (jdump(state), now_iso(), trigger_id))
        return {"fired": fired, "baseline": baseline_only, "next_poll_at": next_poll}

    def record_github_error(self, trigger_id: str, error: str, interval_s: int = 30) -> None:
        """Back off after a failed poll without touching the baseline/seen state."""
        from datetime import timedelta

        now_dt = _parse_utc(now_iso())
        backoff = max(10, min(int(interval_s), 60))
        next_poll = (now_dt + timedelta(seconds=backoff)).isoformat(timespec="milliseconds").replace("+00:00", "Z")
        with self.db.write() as conn:
            row = conn.execute("SELECT * FROM triggers WHERE id = ?", (trigger_id,)).fetchone()
            if row is None:
                return
            state = jload(row["state"], {})
            state["last_poll_at"] = now_iso()
            state["next_poll_at"] = next_poll
            state["last_error"] = error[:300]
            conn.execute("UPDATE triggers SET state = ?, updated_at = ? WHERE id = ?", (jdump(state), now_iso(), trigger_id))


# ------------------------------------------------- GitHub payload → events


def prepare_github_events(kind: str, config: dict[str, Any], raw: dict[str, Any]) -> list[dict[str, Any]]:
    events: list[dict[str, Any]] = []
    if kind == "github_pull_request":
        for item in raw.get("items") or []:
            if not isinstance(item, dict):
                continue
            base_ref = ((item.get("base") or {}).get("ref") or "")
            if config.get("base_branch") and base_ref != config["base_branch"]:
                continue
            if "draft" in config and bool(item.get("draft")) != config["draft"]:
                continue
            if config.get("label"):
                labels = {lb.get("name") for lb in (item.get("labels") or []) if isinstance(lb, dict)}
                if config["label"] not in labels:
                    continue
            number = item.get("number")
            updated = str(item.get("updated_at") or "")
            if number is None or not updated:
                continue
            head = ((item.get("head") or {}).get("ref") or "")
            context = {
                "trigger": "github_pull_request",
                "repo": config["repo"],
                "action": "updated",
                "number": number,
                "title": item.get("title") or "",
                "url": item.get("html_url") or "",
                "author": ((item.get("user") or {}).get("login") or ""),
                "head": head,
                "base": base_ref,
                "draft": bool(item.get("draft")),
                "payload": item,
            }
            events.append({"key": f"pull:{number}", "marker": updated, "occurrence": f"pull:{number}:{updated}", "context": context})
    elif kind == "github_workflow_run":
        allowed = set(config.get("conclusions") or ["failure"])
        for item in raw.get("items") or []:
            if not isinstance(item, dict):
                continue
            if item.get("status") not in (None, "completed"):
                continue
            conclusion = item.get("conclusion")
            if conclusion not in allowed:
                continue
            path_value = str(item.get("path") or "")
            if config.get("workflow") and config["workflow"] not in {item.get("name"), path_value, path_value.rsplit("/", 1)[-1]}:
                continue
            if config.get("branch") and item.get("head_branch") != config["branch"]:
                continue
            run_id = item.get("id")
            attempt = item.get("run_attempt") or 1
            if run_id is None:
                continue
            marker = f"{attempt}:{item.get('updated_at') or ''}"
            context = {
                "trigger": "github_workflow_run",
                "repo": config["repo"],
                "action": "completed",
                "run_id": run_id,
                "name": item.get("name") or "",
                "workflow": item.get("name") or item.get("path") or "",
                "conclusion": conclusion,
                "branch": item.get("head_branch") or "",
                "url": item.get("html_url") or "",
                "event": item.get("event") or "",
                "run_attempt": attempt,
                "payload": item,
            }
            events.append({"key": f"run:{run_id}", "marker": marker, "occurrence": f"run:{run_id}:{attempt}", "context": context})
    return events

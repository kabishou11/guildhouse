"""Accounting helpers for model calls whose outcome is ambiguous."""

from __future__ import annotations

import sqlite3
from typing import Any

from .budget import charge_unknown_tree, release_tree
from .util import jload, now_iso

TERMINAL_STATUSES = ("completed", "partial", "failed", "cancelled")


def last_assistant_text(checkpoint: dict[str, Any]) -> str:
    for msg in reversed(checkpoint.get("messages") or []):
        if msg.get("role") == "assistant" and (msg.get("content") or "").strip():
            return str(msg["content"]).strip()
    return ""


def settle_prepared_as_unknown(
    conn: sqlite3.Connection,
    run_row: dict[str, Any],
    checkpoint: dict[str, Any],
    *,
    reason: str = "outcome_unknown",
) -> dict[str, Any]:
    """Resolve an in-flight ``llm_calls`` row left behind by a crash or cancel.

    - ``prepared``  -> charge the reservation conservatively as spent, mark the
      call ``outcome_unknown`` and record a usage row with ``source='unknown_estimate'``.
    - ``failed``    -> release the reservation (provider rejected before billing).
    - ``completed`` -> leave untouched; caller may replay the stored response.
    - missing       -> clear the pending pointer; nothing to charge.

    Returns ``{kind, checkpoint, cost_delta}``. The caller is responsible for
    persisting the returned checkpoint when it updates the run.
    """
    call_id = checkpoint.get("pending_call_id")
    if not call_id:
        return {"kind": "none", "checkpoint": checkpoint, "cost_delta": 0.0}
    call = conn.execute("SELECT * FROM llm_calls WHERE id = ?", (call_id,)).fetchone()
    now = now_iso()
    if call is None:
        checkpoint["pending_call_id"] = None
        orphan = float(run_row.get("reserved_usd") or 0.0)
        if orphan > 0:
            release_tree(conn, run_row["session_id"], orphan)
            conn.execute(
                "UPDATE runs SET reserved_usd = 0, updated_at = ? WHERE id = ?",
                (now, run_row["id"]),
            )
        return {"kind": "missing", "checkpoint": checkpoint, "cost_delta": 0.0}
    status = call["status"]
    reserved = float(call["reserved_usd"] or 0.0)
    if status == "completed":
        return {"kind": "completed", "checkpoint": checkpoint, "cost_delta": 0.0}
    if status == "failed":
        release_tree(conn, run_row["session_id"], reserved)
        checkpoint["pending_call_id"] = None
        conn.execute(
            "UPDATE runs SET reserved_usd = MAX(0, reserved_usd - ?), updated_at = ? WHERE id = ?",
            (reserved, now, run_row["id"]),
        )
        return {"kind": "released", "checkpoint": checkpoint, "cost_delta": 0.0}
    if status != "prepared":
        # Already resolved in an earlier transaction (e.g. outcome_unknown): never charge twice.
        checkpoint["pending_call_id"] = None
        return {"kind": "already_unknown", "checkpoint": checkpoint, "cost_delta": 0.0, "reason": reason}
    charge_unknown_tree(conn, run_row["session_id"], reserved)
    conn.execute(
        "UPDATE llm_calls SET status = 'outcome_unknown', completed_at = ?, cost_usd = ? WHERE id = ? AND status = 'prepared'",
        (now, reserved, call_id),
    )
    conn.execute(
        """INSERT OR IGNORE INTO usage_ledger
           (session_id, run_id, agent_id, llm_call_id, provider, model, prompt_tokens, completion_tokens, cache_read_tokens, cost_usd, source, created_at)
           VALUES (?, ?, ?, ?, ?, ?, 0, 0, 0, ?, 'unknown_estimate', ?)""",
        (
            run_row["session_id"],
            run_row["id"],
            run_row["agent_id"],
            call_id,
            call["provider"],
            call["model"],
            reserved,
            now,
        ),
    )
    checkpoint["pending_call_id"] = None
    conn.execute(
        "UPDATE runs SET reserved_usd = MAX(0, reserved_usd - ?), cost_usd = cost_usd + ?, updated_at = ? WHERE id = ?",
        (reserved, reserved, now, run_row["id"]),
    )
    return {"kind": "unknown", "checkpoint": checkpoint, "cost_delta": reserved, "reason": reason}


def apply_response(checkpoint: dict[str, Any], response: Any, call_index: int) -> None:
    """Record an assistant reply (text + tool calls) in the run checkpoint."""
    messages = checkpoint.setdefault("messages", [])
    calls = [
        {"id": tc.id, "name": tc.name, "arguments": tc.arguments or {}}
        for tc in (response.tool_calls or [])
    ]
    messages.append({"role": "assistant", "content": response.text or "", "tool_calls": calls})
    checkpoint["pending"] = [
        {"id": c["id"], "name": c["name"], "args": c["arguments"], "result": None} for c in calls
    ]
    checkpoint["turns"] = call_index + 1
    checkpoint["pending_call_id"] = None


def normalize_tool_call_ids(tool_calls: list[Any], call_index: int) -> None:
    seen: set[str] = set()
    for idx, tc in enumerate(tool_calls):
        cid = tc.id or f"call_{call_index}_{idx}"
        if cid in seen:
            cid = f"call_{call_index}_{idx}_{len(seen)}"
        seen.add(cid)
        tc.id = cid
        tc.name = str(tc.name)[:64]
        if not isinstance(tc.arguments, dict):
            tc.arguments = {}


REDACTED_SENSITIVE_EXCERPT = "[redacted: sensitive file content was read under human approval and is not copied into delegated reports]"


def child_evidence(conn: sqlite3.Connection, run_id: str) -> list[dict[str, Any]]:
    from .policy import is_sensitive_path

    rows = conn.execute(
        "SELECT path, line_start, line_end, excerpt, excerpt_sha256, source_tool FROM evidence WHERE run_id = ? ORDER BY id ASC LIMIT 12",
        (run_id,),
    ).fetchall()
    out = []
    for r in rows:
        excerpt = (r["excerpt"] or "")[:280]
        if is_sensitive_path(r["path"]):
            excerpt = REDACTED_SENSITIVE_EXCERPT
        out.append(
            {
                "path": r["path"],
                "line_start": r["line_start"],
                "line_end": r["line_end"],
                "excerpt": excerpt,
                "sha256": r["excerpt_sha256"],
                "source": r["source_tool"],
            }
        )
    return out


def build_child_report(conn: sqlite3.Connection, child: dict[str, Any], agent_name: str) -> dict[str, Any]:
    """Assemble a child's report. Evidence comes from the engine's own log, never the model's claims."""
    report_evidence = child_evidence(conn, child["id"])
    artifacts = conn.execute(
        "SELECT id, name, mime, sha256, size_bytes FROM artifacts WHERE run_id = ? ORDER BY created_at ASC",
        (child["id"],),
    ).fetchall()
    usage = conn.execute(
        "SELECT COALESCE(SUM(prompt_tokens),0) AS pin, COALESCE(SUM(completion_tokens),0) AS pout FROM usage_ledger WHERE run_id = ?",
        (child["id"],),
    ).fetchone()
    flags = list(jload(child.get("flags"), []) or [])
    brief = jload(child.get("brief"), {}) or {}
    if brief.get("output", {}).get("evidence_required", True) and not report_evidence:
        flags.append({"pattern": "evidence_missing", "excerpt": "no evidence was collected by tool calls in this child run"})
    summary = (child.get("summary") or child.get("error") or "").strip()
    if len(summary) > 3000:
        summary = summary[:3000] + "…"
    return {
        "run_id": child["id"],
        "role": agent_name,
        "status": child["status"],
        "termination_reason": child.get("termination_reason"),
        "summary": summary,
        "evidence": report_evidence[:10],
        "artifacts": [
            {"id": a["id"], "name": a["name"], "mime": a["mime"], "sha256": a["sha256"], "size_bytes": a["size_bytes"]}
            for a in artifacts
        ],
        "usage": {
            "cost_usd": round(float(child.get("cost_usd") or 0), 6),
            "tokens_in": int(usage["pin"] or 0),
            "tokens_out": int(usage["pout"] or 0),
            "turns": int(child.get("turns") or 0),
        },
        "flags": flags,
    }

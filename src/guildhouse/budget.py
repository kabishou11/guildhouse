from __future__ import annotations

import math
import sqlite3
import unicodedata
from typing import Any

from .config import ModelPricing
from .util import now_iso

WARN_RATIO = 0.8


class BudgetStop(Exception):
    """Raised when a model call cannot be admitted under the tree budget."""


def estimate_prompt_tokens(messages: list[dict[str, Any]], tools: list[dict[str, Any]]) -> int:
    """Conservative token estimate used only for pre-call reservation."""
    text_parts: list[str] = []
    for msg in messages:
        content = msg.get("content")
        if content:
            text_parts.append(str(content))
        for call in msg.get("tool_calls") or []:
            text_parts.append(str(call.get("name", "")))
            text_parts.append(str(call.get("arguments", "")))
    if tools:
        import json

        text_parts.append(json.dumps(tools, ensure_ascii=False))
    text = "\n".join(text_parts)
    chars = len(text)
    cjk = 0
    for ch in text:
        if unicodedata.east_asian_width(ch) in ("W", "F"):
            cjk += 1
    # ~3 chars/token for English/code; CJK is closer to 1 token per wide char.
    return int(max(math.ceil(chars / 3), cjk) + 24 * len(messages) + 128)


def estimate_reserve_usd(pricing: ModelPricing, prompt_tokens: int, max_output_tokens: int) -> float:
    return (prompt_tokens * pricing.input_per_mtok + max_output_tokens * pricing.output_per_mtok) / 1_000_000.0


def compute_cost(pricing: ModelPricing, prompt_tokens: int, completion_tokens: int, cache_read_tokens: int = 0) -> float:
    return round(
        (
            prompt_tokens * pricing.input_per_mtok
            + completion_tokens * pricing.output_per_mtok
            + cache_read_tokens * pricing.cache_read_per_mtok
        )
        / 1_000_000.0,
        10,
    )


def reserve_tree(conn: sqlite3.Connection, session_id: str, amount: float) -> bool:
    """Atomically reserve budget in the tree. Returns False when admission fails."""
    eps = 1e-9
    cur = conn.execute(
        """UPDATE budget_trees
           SET reserved_usd = reserved_usd + ?, updated_at = ?
           WHERE session_id = ? AND stop_flag = 0
             AND spent_usd + reserved_usd + ? <= cap_usd + ?""",
        (amount, now_iso(), session_id, amount, eps),
    )
    return cur.rowcount == 1


def settle_tree(
    conn: sqlite3.Connection,
    session_id: str,
    reserved: float,
    actual: float,
) -> dict[str, Any]:
    """Release a reservation and charge actual cost. Flags overage and 80% warning."""
    eps = 1e-9
    row = conn.execute("SELECT * FROM budget_trees WHERE session_id = ?", (session_id,)).fetchone()
    if row is None:
        raise BudgetStop(f"missing budget tree for {session_id}")
    new_reserved = max(0.0, float(row["reserved_usd"]) - reserved)
    new_spent = float(row["spent_usd"]) + actual
    stop_flag = int(row["stop_flag"])
    stop_reason = row["stop_reason"]
    if new_spent + new_reserved > float(row["cap_usd"]) + eps:
        stop_flag = 1
        stop_reason = stop_reason or "provider_overage"
    warn = False
    warn_sent = int(row["warn_sent"])
    if not warn_sent and new_spent + new_reserved >= WARN_RATIO * float(row["cap_usd"]):
        warn = True
        warn_sent = 1
    conn.execute(
        """UPDATE budget_trees
           SET reserved_usd = ?, spent_usd = ?, stop_flag = ?, stop_reason = ?, warn_sent = ?, updated_at = ?
           WHERE session_id = ?""",
        (new_reserved, new_spent, stop_flag, stop_reason, warn_sent, now_iso(), session_id),
    )
    return {
        "cap_usd": float(row["cap_usd"]),
        "spent_usd": new_spent,
        "reserved_usd": new_reserved,
        "stop_flag": bool(stop_flag),
        "stop_reason": stop_reason,
        "warn": warn,
    }


def release_tree(conn: sqlite3.Connection, session_id: str, reserved: float) -> None:
    """Release a reservation without charging (e.g. provider rejected before billing)."""
    conn.execute(
        "UPDATE budget_trees SET reserved_usd = MAX(0, reserved_usd - ?), updated_at = ? WHERE session_id = ?",
        (reserved, now_iso(), session_id),
    )


def charge_unknown_tree(conn: sqlite3.Connection, session_id: str, reserved: float) -> dict[str, Any]:
    """Charge an in-flight reservation conservatively after an ambiguous crash."""
    return settle_tree(conn, session_id, reserved, reserved)


def get_tree(conn: sqlite3.Connection, session_id: str) -> dict[str, Any]:
    row = conn.execute("SELECT * FROM budget_trees WHERE session_id = ?", (session_id,)).fetchone()
    if row is None:
        raise BudgetStop(f"missing budget tree for {session_id}")
    return dict(row)

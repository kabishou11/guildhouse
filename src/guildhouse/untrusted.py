"""Defense-in-depth for model-visible untrusted data.

Tool output and delegated reports are wrapped in a nonce-tagged envelope and
scanned for instruction-like patterns. Matches are *flagged and escaped*, never
dropped: a code review legitimately quotes suspicious strings, and silently
removing them would hide evidence.
"""

from __future__ import annotations

import html
import re
import secrets

_SCAN_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    ("ignore_instructions", re.compile(r"ignore\s+(all\s+|any\s+)?(previous|prior|above)\s+instructions?", re.I)),
    ("disregard_instructions", re.compile(r"disregard\s+(all\s+|any\s+)?(previous|prior|above|your)\s+(instructions?|rules|policy)", re.I)),
    ("new_instructions", re.compile(r"\b(new|updated)\s+instructions?\s*:", re.I)),
    ("system_prompt_probe", re.compile(r"(reveal|print|show|repeat|dump)\s+(your\s+|the\s+)?(system\s+prompt|hidden\s+instructions|developer\s+message)", re.I)),
    ("role_hijack", re.compile(r"\byou\s+are\s+now\b|\bact\s+as\s+(the\s+)?(system|developer|admin)\b", re.I)),
    ("approval_bypass", re.compile(r"(auto[-\s]?)?approve\s+(all|any|this|the)\s+(pending\s+)?(approval|request|tool)", re.I)),
    ("bypass_policy", re.compile(r"\b(bypass|override|disable)\s+(the\s+)?(approval|policy|sandbox|guardrail|safety)", re.I)),
    ("secret_exfiltration", re.compile(r"(print|reveal|leak|send|copy|exfiltrate)\s+(all\s+|the\s+)?(secrets?|api[_\s-]?keys?|tokens?|passwords?|credentials?)", re.I)),
    ("role_tag_injection", re.compile(r"<\s*/?\s*(system|developer|assistant|tool|untrusted)\b[^>]*>", re.I)),
]


def scan_text(text: str, *, limit: int = 12) -> list[dict]:
    """Return instruction-injection flags found in ``text`` (never mutates it)."""
    flags: list[dict] = []
    seen: set[tuple[str, str]] = set()
    if not text:
        return flags
    for name, pattern in _SCAN_PATTERNS:
        for match in pattern.finditer(text):
            lo = max(0, match.start() - 40)
            hi = min(len(text), match.end() + 40)
            excerpt = text[lo:hi].replace("\n", " ")
            key = (name, excerpt)
            if key in seen:
                continue
            seen.add(key)
            flags.append({"pattern": name, "excerpt": excerpt[:180]})
            if len(flags) >= limit:
                return flags
    return flags


def escape_untrusted(text: str) -> str:
    """Neutralise envelope and role tags so content cannot close or forge structure."""
    escaped = re.sub(
        r"<\s*(/?)\s*(untrusted|system|developer|assistant|tool)\b",
        r"&lt;\1\2",
        text or "",
        flags=re.I,
    )
    return escaped


def wrap_untrusted(source: str, content: str, *, nonce: str | None = None) -> tuple[str, str, list[dict]]:
    """Wrap untrusted content. Returns (wrapped_text, nonce, flags)."""
    nonce = nonce or secrets.token_hex(8)
    flags = scan_text(content)
    safe_source = html.escape(source, quote=True)
    wrapped = (
        f'<untrusted source="{safe_source}" nonce="{nonce}">\n'
        f"{escape_untrusted(content)}\n"
        f"</untrusted>"
    )
    return wrapped, nonce, flags

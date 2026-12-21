from __future__ import annotations

import json
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from .util import valid_agent_name

BASE_TOOLS = ("list_files", "read_file", "search_text", "write_artifact", "delegate", "send_message", "topic_update")
READ_TOOLS = ("list_files", "read_file", "search_text")

IGNORED_DIRS = {
    ".git",
    ".hg",
    ".svn",
    "node_modules",
    ".venv",
    "venv",
    "__pycache__",
    ".mypy_cache",
    ".pytest_cache",
    ".ruff_cache",
    "dist",
    "build",
    ".next",
    ".idea",
    ".vscode",
    "target",
}

SENSITIVE_BASENAMES = {
    ".env",
    "credentials.json",
    ".npmrc",
    ".pypirc",
    "id_rsa",
    "id_ed25519",
}
SENSITIVE_SUFFIXES = (".pem", ".key", ".p12", ".pfx", ".keystore")
SENSITIVE_DIRS = {"secrets", ".secrets", "credentials"}


class PolicyError(Exception):
    pass


# ---------------------------------------------------------------------------
# Paths and scopes
# ---------------------------------------------------------------------------


def normalize_rel_path(path: str, *, allow_dot: bool = True) -> str:
    if not isinstance(path, str):
        raise PolicyError("path must be a string")
    raw = path.strip()
    if not raw:
        raise PolicyError("path must not be empty")
    if "\x00" in raw:
        raise PolicyError("path contains NUL byte")
    if "\\" in raw:
        raise PolicyError("backslashes are not allowed in paths")
    if raw.startswith("/") or raw.startswith("~"):
        raise PolicyError("absolute paths are not allowed")
    parts: list[str] = []
    for part in raw.split("/"):
        if part in ("", "."):
            continue
        if part == "..":
            raise PolicyError("parent traversal ('..') is not allowed")
        parts.append(part)
    if not parts:
        if allow_dot:
            return "."
        raise PolicyError("path must point to a file or directory below the workspace root")
    return "/".join(parts)


def is_within_prefix(rel: str, prefix: str) -> bool:
    if prefix == ".":
        return True
    return rel == prefix or rel.startswith(prefix + "/")


def scope_allows(scope_paths: list[str], rel: str) -> bool:
    return any(is_within_prefix(rel, p) for p in scope_paths)


def scope_is_subset(child_paths: list[str], parent_paths: list[str]) -> bool:
    for child in child_paths:
        if child == ".":
            if "." not in parent_paths:
                return False
        elif not scope_allows(parent_paths, child):
            return False
    return True


def is_sensitive_path(rel: str) -> bool:
    rel = rel.lower().strip("/")
    parts = [part for part in rel.split("/") if part]
    if not parts:
        return False
    base = parts[-1]
    if base in SENSITIVE_BASENAMES or base == ".env" or base.startswith(".env."):
        return True
    if base.startswith("id_rsa") or base.startswith("id_ed25519"):
        return True
    if any(base.endswith(suffix) for suffix in SENSITIVE_SUFFIXES):
        return True
    # Check every component, including the basename: a file named `secrets` or
    # `credentials`, or anything inside a directory named `.env`, is sensitive too.
    if any(part in SENSITIVE_DIRS for part in parts):
        return True
    if any(part == ".env" or part.startswith(".env.") for part in parts[:-1]):
        return True
    return False


def approval_requirement(tool_name: str, args: dict[str, Any]) -> dict[str, Any] | None:
    """Return an approval request payload if this tool call needs a human decision."""
    if tool_name == "read_file":
        try:
            rel = normalize_rel_path(str(args.get("path", "")))
        except PolicyError:
            return None  # invalid paths are rejected by the tool, not approved
        if is_sensitive_path(rel):
            return {
                "tool": "read_file",
                "path": rel,
                "summary": f"Read sensitive file `{rel}`",
                "reason": "Sensitive files require an explicit human decision before an agent can read them.",
            }
    return None


# ---------------------------------------------------------------------------
# Charters
# ---------------------------------------------------------------------------


class DelegatePolicy(BaseModel):
    model_config = ConfigDict(extra="forbid")
    roles: list[str] = Field(default_factory=list, max_length=12)
    max_parallel: int = Field(default=2, ge=1, le=4)
    max_depth: int = Field(default=1, ge=0, le=2)
    max_dispatches: int = Field(default=4, ge=1, le=8)

    @field_validator("roles")
    @classmethod
    def _roles(cls, value: list[str]) -> list[str]:
        cleaned: list[str] = []
        for role in value:
            if not valid_agent_name(role):
                raise ValueError(f"invalid role name: {role!r}")
            if role not in cleaned:
                cleaned.append(role)
        return cleaned


class MessagingPolicy(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    allow: list[str] = Field(default_factory=list, max_length=12)
    max_hops: int = Field(default=2, ge=0, le=5)
    max_chain_messages: int = Field(default=4, ge=1, le=20)
    inbound_budget_usd: float = Field(default=0.25, gt=0, le=50)

    @field_validator("allow")
    @classmethod
    def _allow(cls, value: list[str]) -> list[str]:
        cleaned: list[str] = []
        for name in value:
            if not valid_agent_name(name):
                raise ValueError(f"invalid recipient name: {name!r}")
            if name not in cleaned:
                cleaned.append(name)
        return cleaned


class BudgetPolicy(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    max_turns: int = Field(default=12, ge=1, le=50)
    max_cost_usd: float = Field(default=2.0, gt=0, le=1000)
    max_wall_s: int = Field(default=300, ge=5, le=3600)
    max_output_tokens: int = Field(default=2048, ge=128, le=32000)


class CharterSpec(BaseModel):
    model_config = ConfigDict(extra="forbid")
    identity: str = Field(min_length=1, max_length=240)
    domain: str = Field(min_length=1, max_length=240)
    scope: str = Field(min_length=1, max_length=600)
    instructions: str = Field(default="", max_length=8000)
    model: str = Field(min_length=3, max_length=120)
    tools: list[str] = Field(default_factory=lambda: ["list_files", "read_file", "search_text"])
    delegates: DelegatePolicy = Field(default_factory=DelegatePolicy)
    messaging: MessagingPolicy = Field(default_factory=MessagingPolicy)
    budget: BudgetPolicy = Field(default_factory=BudgetPolicy)

    @field_validator("tools")
    @classmethod
    def _tools(cls, value: list[str]) -> list[str]:
        cleaned: list[str] = []
        for tool in value:
            if tool not in BASE_TOOLS:
                raise ValueError(f"unknown tool {tool!r}; allowed: {', '.join(BASE_TOOLS)}")
            if tool not in cleaned:
                cleaned.append(tool)
        if not cleaned:
            raise ValueError("at least one tool is required")
        return cleaned

    @field_validator("model")
    @classmethod
    def _model(cls, value: str) -> str:
        if "/" not in value:
            raise ValueError("model must look like '<provider>/<model>' (e.g. 'mock/demo-chief' or 'openai/gpt-4.1-mini')")
        provider, model = value.split("/", 1)
        if not provider or not model:
            raise ValueError("model must look like '<provider>/<model>'")
        return value

    @model_validator(mode="after")
    def _consistency(self) -> CharterSpec:
        if "delegate" in self.tools and not self.delegates.roles:
            raise ValueError("tool 'delegate' requires delegates.roles to be non-empty")
        if self.delegates.roles and "delegate" not in self.tools:
            raise ValueError("delegates.roles requires 'delegate' in tools")
        if "send_message" in self.tools and not self.messaging.allow:
            raise ValueError("tool 'send_message' requires messaging.allow to be non-empty")
        if self.messaging.allow and "send_message" not in self.tools:
            raise ValueError("messaging.allow requires 'send_message' in tools")
        if self.identity.strip() == "" or self.domain.strip() == "" or self.scope.strip() == "":
            raise ValueError("identity, domain and scope must not be blank")
        return self


# ---------------------------------------------------------------------------
# Delegation brief
# ---------------------------------------------------------------------------

MAX_BRIEF_BYTES = 8192


class BriefScope(BaseModel):
    model_config = ConfigDict(extra="forbid")
    will_touch: list[str] = Field(default_factory=list, max_length=20)
    read_only: Literal[True] = True
    paths: list[str] = Field(default_factory=list, max_length=50)


class BriefOutput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    evidence_required: Literal[True] = True


class Brief(BaseModel):
    model_config = ConfigDict(extra="forbid")
    goal: str = Field(min_length=8, max_length=4000)
    scope: BriefScope = Field(default_factory=BriefScope)
    output: BriefOutput = Field(default_factory=BriefOutput)
    boundaries: list[str] = Field(min_length=1, max_length=10)
    deadline_ms: int | None = Field(default=None, ge=1000, le=300000)

    @field_validator("goal")
    @classmethod
    def _goal(cls, value: str) -> str:
        if len(value.strip()) < 8:
            raise ValueError("goal must contain at least 8 non-whitespace characters")
        return value.strip()

    @field_validator("boundaries")
    @classmethod
    def _boundaries(cls, value: list[str]) -> list[str]:
        cleaned = [b.strip()[:300] for b in value if b and b.strip()]
        if not cleaned:
            raise ValueError("at least one boundary is required")
        return cleaned[:10]


def validate_brief(raw: Any) -> tuple[Brief | None, str | None]:
    """Validate the model-supplied brief. Returns (brief, error)."""
    if not isinstance(raw, dict):
        return None, "brief must be a JSON object"
    try:
        b = Brief.model_validate(raw)
    except Exception as exc:  # pydantic ValidationError
        return None, f"invalid brief: {str(exc).splitlines()[0][:300]}"
    size = len(json.dumps(raw, ensure_ascii=False).encode("utf-8"))
    if size > MAX_BRIEF_BYTES:
        return None, f"brief is too large ({size} bytes > {MAX_BRIEF_BYTES})"
    return b, None

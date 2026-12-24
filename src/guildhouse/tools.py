from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from . import jail
from .policy import PolicyError, normalize_rel_path
from .util import sha256_hex

ARTIFACT_MIME_TYPES = ("text/markdown", "text/plain", "application/json", "text/csv")
MAX_ARTIFACT_BYTES = 256 * 1024

TOOL_DESCRIPTIONS = {
    "list_files": "List files inside the workspace scope. Read-only.",
    "read_file": "Read a UTF-8 text file with line numbers (max 400 lines / 256 KB). Sensitive paths require human approval.",
    "search_text": "Search text files in scope for a literal string or regular expression. Sensitive files are skipped. Returns path:line:text hits.",
    "write_artifact": "Create a deliverable in the managed artifact store (never edits the workspace).",
    "delegate": "Delegate a bounded read-only subtask to another agent. The child gets a fresh context with only your brief and returns a summary plus engine-collected evidence.",
    "send_message": "Queue a durable asynchronous message for another agent. Returns immediately.",
    "topic_update": "Update a Topic you belong to: append a note, or (responsible agent only) revise the versioned brief, set waiting_on, or publish result_ready.",
}


class ListFilesArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")
    path: str = "."
    limit: int = Field(default=100, ge=1, le=200)


class ReadFileArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")
    path: str = Field(min_length=1, max_length=400)
    start_line: int | None = Field(default=None, ge=1)
    end_line: int | None = Field(default=None, ge=1)


class SearchTextArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")
    query: str = Field(min_length=1, max_length=200)
    path: str = "."
    regex: bool = False
    max_hits: int = Field(default=20, ge=1, le=50)


class WriteArtifactArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str = Field(min_length=1, max_length=100)
    content: str = Field(min_length=1, max_length=MAX_ARTIFACT_BYTES)
    mime: str = "text/markdown"


class SendMessageArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")
    to: str = Field(min_length=2, max_length=40)
    subject: str = Field(default="", max_length=200)
    body: str = Field(min_length=1, max_length=8000)


class TopicBriefPatch(BaseModel):
    model_config = ConfigDict(extra="forbid")
    summary: str | None = Field(default=None, max_length=2000)
    facts: str | None = Field(default=None, max_length=4000)
    next: str | None = Field(default=None, max_length=2000)
    limitations: str | None = Field(default=None, max_length=2000)


class TopicUpdateArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")
    topic_id: str = Field(min_length=4, max_length=80)
    brief: TopicBriefPatch | None = None
    waiting_on: str | None = Field(default=None, max_length=500)
    result_ready: bool = False
    note: str | None = Field(default=None, max_length=2000)
    if_version: int | None = Field(default=None, ge=1)


ARG_MODELS: dict[str, type[BaseModel]] = {
    "list_files": ListFilesArgs,
    "read_file": ReadFileArgs,
    "search_text": SearchTextArgs,
    "write_artifact": WriteArtifactArgs,
    "send_message": SendMessageArgs,
    "topic_update": TopicUpdateArgs,
}


def _fmt_validation_error(exc: ValidationError) -> str:
    first = exc.errors()[0]
    loc = ".".join(str(p) for p in first.get("loc", []))
    return f"{loc}: {first.get('msg', 'invalid value')}"


def validate_tool_args(tool_name: str, args: Any) -> BaseModel:
    if not isinstance(args, dict):
        raise PolicyError("tool arguments must be a JSON object")
    model = ARG_MODELS.get(tool_name)
    if model is None:
        raise PolicyError(f"unknown or non-schema tool {tool_name!r}")
    try:
        return model.model_validate(args)
    except ValidationError as exc:
        raise PolicyError(f"invalid arguments for {tool_name}: {_fmt_validation_error(exc)}") from exc


def validate_artifact_name(name: str) -> str:
    import re

    if not re.match(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,80}$", name or "") or ".." in name:
        raise PolicyError("artifact name must be a simple file name like 'review.md' (letters, digits, . _ -)")
    return name


def build_tool_schemas(tools: list[str], delegate_roles: list[str]) -> list[dict[str, Any]]:
    schemas: list[dict[str, Any]] = []
    if "list_files" in tools:
        schemas.append(
            {
                "name": "list_files",
                "description": TOOL_DESCRIPTIONS["list_files"],
                "parameters": {
                    "type": "object",
                    "additionalProperties": False,
                    "properties": {
                        "path": {"type": "string", "default": "."},
                        "limit": {"type": "integer", "minimum": 1, "maximum": 200, "default": 100},
                    },
                },
            }
        )
    if "read_file" in tools:
        schemas.append(
            {
                "name": "read_file",
                "description": TOOL_DESCRIPTIONS["read_file"],
                "parameters": {
                    "type": "object",
                    "additionalProperties": False,
                    "required": ["path"],
                    "properties": {
                        "path": {"type": "string"},
                        "start_line": {"type": "integer", "minimum": 1},
                        "end_line": {"type": "integer", "minimum": 1},
                    },
                },
            }
        )
    if "search_text" in tools:
        schemas.append(
            {
                "name": "search_text",
                "description": TOOL_DESCRIPTIONS["search_text"],
                "parameters": {
                    "type": "object",
                    "additionalProperties": False,
                    "required": ["query"],
                    "properties": {
                        "query": {"type": "string"},
                        "path": {"type": "string", "default": "."},
                        "regex": {"type": "boolean", "default": False},
                        "max_hits": {"type": "integer", "minimum": 1, "maximum": 50, "default": 20},
                    },
                },
            }
        )
    if "write_artifact" in tools:
        schemas.append(
            {
                "name": "write_artifact",
                "description": TOOL_DESCRIPTIONS["write_artifact"],
                "parameters": {
                    "type": "object",
                    "additionalProperties": False,
                    "required": ["name", "content"],
                    "properties": {
                        "name": {"type": "string"},
                        "content": {"type": "string"},
                        "mime": {"type": "string", "enum": list(ARTIFACT_MIME_TYPES), "default": "text/markdown"},
                    },
                },
            }
        )
    if "delegate" in tools:
        brief_schema = {
            "type": "object",
            "additionalProperties": False,
            "required": ["goal", "scope", "output", "boundaries"],
            "properties": {
                "goal": {"type": "string", "minLength": 8, "maxLength": 4000},
                "scope": {
                    "type": "object",
                    "additionalProperties": False,
                    "required": ["read_only"],
                    "properties": {
                        "will_touch": {"type": "array", "maxItems": 20, "items": {"type": "string"}},
                        "read_only": {"type": "boolean", "enum": [True]},
                        "paths": {"type": "array", "maxItems": 50, "items": {"type": "string"}},
                    },
                },
                "output": {
                    "type": "object",
                    "additionalProperties": False,
                    "required": ["evidence_required"],
                    "properties": {"evidence_required": {"type": "boolean", "enum": [True]}},
                },
                "boundaries": {"type": "array", "minItems": 1, "maxItems": 10, "items": {"type": "string"}},
                "deadline_ms": {"type": "integer", "minimum": 1000, "maximum": 300000},
            },
        }
        schemas.append(
            {
                "name": "delegate",
                "description": TOOL_DESCRIPTIONS["delegate"],
                "parameters": {
                    "type": "object",
                    "additionalProperties": False,
                    "required": ["role", "brief"],
                    "properties": {
                        "role": {"type": "string", "enum": list(delegate_roles)},
                        "brief": brief_schema,
                    },
                },
            }
        )
    if "send_message" in tools:
        schemas.append(
            {
                "name": "send_message",
                "description": TOOL_DESCRIPTIONS["send_message"],
                "parameters": {
                    "type": "object",
                    "additionalProperties": False,
                    "required": ["to", "body"],
                    "properties": {
                        "to": {"type": "string"},
                        "subject": {"type": "string"},
                        "body": {"type": "string"},
                    },
                },
            }
        )
    if "topic_update" in tools:
        schemas.append(
            {
                "name": "topic_update",
                "description": TOOL_DESCRIPTIONS["topic_update"],
                "parameters": {
                    "type": "object",
                    "additionalProperties": False,
                    "required": ["topic_id"],
                    "properties": {
                        "topic_id": {"type": "string"},
                        "brief": {
                            "type": "object",
                            "additionalProperties": False,
                            "properties": {
                                "summary": {"type": "string", "maxLength": 2000},
                                "facts": {"type": "string", "maxLength": 4000},
                                "next": {"type": "string", "maxLength": 2000},
                                "limitations": {"type": "string", "maxLength": 2000},
                            },
                        },
                        "waiting_on": {"type": "string", "maxLength": 500},
                        "result_ready": {"type": "boolean"},
                        "note": {"type": "string", "maxLength": 2000},
                        "if_version": {"type": "integer", "minimum": 1},
                    },
                },
            }
        )
    return schemas

@dataclass
class ToolResult:
    content: str
    evidence: list[dict[str, Any]] = field(default_factory=list)


def execute_read_tool(tool_name: str, args: BaseModel, workspace: str, scope_paths: list[str], deadline_s: float = 10.0) -> ToolResult:
    """Run a read-only filesystem tool. Policy/Jail errors propagate as PolicyError."""
    if tool_name == "list_files":
        a = args
        assert isinstance(a, ListFilesArgs)
        entries, truncated = jail.list_files(workspace, scope_paths, prefix=a.path, limit=a.limit, deadline_s=deadline_s)
        if not entries:
            return ToolResult(content="(no files matched)")
        lines = [f"{e['path']}\t{e['size']} B" for e in entries]
        if truncated:
            lines.append(f"… truncated at {len(entries)} entries; narrow the path or raise limit")
        return ToolResult(content="\n".join(lines))

    if tool_name == "read_file":
        a = args
        assert isinstance(a, ReadFileArgs)
        res = jail.read_file(workspace, scope_paths, a.path, start_line=a.start_line, end_line=a.end_line)
        excerpt = res.raw[:1400]
        evidence = [
            {
                "path": res.path,
                "line_start": res.start_line,
                "line_end": res.end_line,
                "excerpt": excerpt,
                "source_tool": "read_file",
            }
        ]
        return ToolResult(content=res.text, evidence=evidence)

    if tool_name == "search_text":
        a = args
        assert isinstance(a, SearchTextArgs)
        res = jail.search_text(workspace, scope_paths, a.query, prefix=a.path, regex=a.regex, max_hits=a.max_hits, deadline_s=deadline_s)
        header = (
            f"query={res['query']!r} hits={len(res['hits'])} files_scanned={res['files_scanned']} "
            f"skipped_sensitive_files={res['skipped_sensitive_files']} truncated={res['truncated']}"
        )
        lines = [header]
        for hit in res["hits"]:
            lines.append(f"{hit['path']}:{hit['line']}: {hit['text']}")
        evidence = []
        for hit in res["hits"][:3]:
            excerpt = hit["text"][:300]
            evidence.append(
                {
                    "path": hit["path"],
                    "line_start": hit["line"],
                    "line_end": hit["line"],
                    "excerpt": excerpt,
                    "source_tool": "search_text",
                }
            )
        return ToolResult(content="\n".join(lines), evidence=evidence)

    raise PolicyError(f"tool {tool_name!r} is not a read-only filesystem tool")


def evidence_fingerprint(ev: dict[str, Any]) -> str:
    return sha256_hex(f"{ev.get('path')}|{ev.get('line_start')}|{ev.get('line_end')}|{ev.get('excerpt')}")


def normalize_scope_paths(raw: Any, fallback: list[str]) -> list[str]:
    if raw is None or raw == []:
        return list(fallback)
    if not isinstance(raw, list) or len(raw) > 50:
        raise PolicyError("scope.paths must be a list of at most 50 relative paths")
    out: list[str] = []
    for item in raw:
        rel = normalize_rel_path(str(item))
        if rel not in out:
            out.append(rel)
    return out

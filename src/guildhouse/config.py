from __future__ import annotations

import math
import os
import secrets
import tomllib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .util import atomic_write_private

DEFAULT_DATA_DIR = "~/.guildhouse"
MOCK_INPUT_PER_MTOK = 2.0
MOCK_OUTPUT_PER_MTOK = 8.0

DEFAULT_CONFIG_TOML = """# Guildhouse configuration. Secrets never live here: reference env vars.
[server]
host = "127.0.0.1"
port = 8787

# Built-in offline provider for `guild demo` and `guild prove` needs no config.
# Add real providers below. A model is referenced as "<provider>/<model>" in a
# charter, and every real model needs an explicit price so budgets can be enforced.

# [providers.openai]
# type = "openai"
# base_url = "https://api.openai.com/v1"      # or LiteLLM: http://127.0.0.1:4000/v1
# api_key_env = "OPENAI_API_KEY"
# timeout_s = 120
#
# [providers.anthropic]
# type = "anthropic"
# base_url = "https://api.anthropic.com"
# api_key_env = "ANTHROPIC_API_KEY"
# timeout_s = 120
# stream = false          # opt out of SSE streaming if an endpoint misbehaves
#
# [pricing."openai/gpt-4.1-mini"]
# input_per_mtok = 0.40
# output_per_mtok = 1.60
# cache_read_per_mtok = 0.10
"""


class ConfigError(Exception):
    pass


@dataclass
class ProviderConfig:
    name: str
    type: str
    base_url: str
    api_key_env: str
    timeout_s: float = 120.0
    api_version: str = "2023-06-01"
    stream: bool = True


@dataclass
class ModelPricing:
    input_per_mtok: float
    output_per_mtok: float
    cache_read_per_mtok: float = 0.0
    source: str = "config"


@dataclass
class Config:
    data_dir: Path
    workspace: Path
    token: str = ""
    host: str = "127.0.0.1"
    port: int = 8787
    allow_remote: bool = False
    max_concurrent_runs: int = 4
    drain_s: float = 0.0
    outbox_retry_base_s: float = 5.0
    gateway_wait_s: float = 120.0
    providers: dict[str, ProviderConfig] = field(default_factory=dict)
    pricing: dict[str, ModelPricing] = field(default_factory=dict)
    config_path: Path | None = None

    @property
    def db_path(self) -> Path:
        return self.data_dir / "guildhouse.db"

    @property
    def lock_path(self) -> Path:
        return self.data_dir / ".lock"

    @property
    def token_path(self) -> Path:
        return self.data_dir / "token"

    def pricing_for(self, model: str) -> ModelPricing | None:
        if model in self.pricing:
            return self.pricing[model]
        provider = model.split("/", 1)[0]
        if provider == "mock":
            return ModelPricing(MOCK_INPUT_PER_MTOK, MOCK_OUTPUT_PER_MTOK, 0.0, "builtin-mock")
        return None

    def provider_config(self, name: str) -> ProviderConfig | None:
        return self.providers.get(name)

    def describe_providers(self) -> list[dict[str, Any]]:
        out = [
            {
                "name": "mock",
                "type": "mock",
                "base_url": "(in-process)",
                "key_present": True,
                "models": sorted(m for m in self.pricing if m.startswith("mock/")),
            }
        ]
        for name, pc in sorted(self.providers.items()):
            out.append(
                {
                    "name": name,
                    "type": pc.type,
                    "base_url": pc.base_url,
                    "key_present": bool(os.environ.get(pc.api_key_env, "")) if pc.api_key_env else True,
                    "models": sorted(m for m in self.pricing if m.startswith(name + "/")),
                    "api_key_env": pc.api_key_env,
                }
            )
        return out


def _parse_config(data_dir: Path, raw: dict[str, Any]) -> Config:
    server = raw.get("server", {}) or {}
    cfg = Config(
        data_dir=data_dir,
        workspace=data_dir / "workspace",
        host=str(server.get("host", "127.0.0.1")),
        port=int(server.get("port", 8787)),
        max_concurrent_runs=int(server.get("max_concurrent_runs", 4)),
    )
    for name, p in (raw.get("providers", {}) or {}).items():
        ptype = str(p.get("type", "openai")).lower()
        if ptype not in ("openai", "anthropic"):
            raise ConfigError(f"provider {name!r}: unsupported type {ptype!r}")
        default_env = "OPENAI_API_KEY" if ptype == "openai" else "ANTHROPIC_API_KEY"
        default_url = "https://api.openai.com/v1" if ptype == "openai" else "https://api.anthropic.com"
        cfg.providers[name] = ProviderConfig(
            name=name,
            type=ptype,
            base_url=str(p.get("base_url", default_url)).rstrip("/"),
            api_key_env=str(p.get("api_key_env", default_env)),
            timeout_s=float(p.get("timeout_s", 120.0)),
            api_version=str(p.get("api_version", "2023-06-01")),
            stream=bool(p.get("stream", True)),
        )
    for model, p in (raw.get("pricing", {}) or {}).items():
        try:
            cfg.pricing[model] = ModelPricing(
                input_per_mtok=float(p["input_per_mtok"]),
                output_per_mtok=float(p["output_per_mtok"]),
                cache_read_per_mtok=float(p.get("cache_read_per_mtok", 0.0)),
                source="config",
            )
        except (KeyError, TypeError, ValueError) as exc:
            raise ConfigError(f"pricing for {model!r} needs numeric input_per_mtok and output_per_mtok") from exc
    return cfg


def ensure_data_dir(data_dir: Path) -> Path:
    data_dir = Path(data_dir).expanduser()
    data_dir.mkdir(parents=True, exist_ok=True)
    try:
        os.chmod(data_dir, 0o700)
    except OSError:
        pass
    return data_dir


def ensure_token(data_dir: Path) -> str:
    token_path = Path(data_dir) / "token"
    token = secrets.token_urlsafe(32)
    try:
        # Exclusive create: if two processes race to initialise, the first token wins
        # and everyone reads the same file instead of overwriting each other.
        fd = os.open(str(token_path), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        try:
            os.write(fd, (token + "\n").encode("utf-8"))
            os.fsync(fd)
        finally:
            os.close(fd)
        return token
    except FileExistsError:
        pass
    import time as _time

    for _ in range(25):
        existing = token_path.read_text(encoding="utf-8").strip() if token_path.exists() else ""
        if existing:
            return existing
        # Another process may have created the file and not finished writing yet.
        _time.sleep(0.02)
    raise RuntimeError(
        f"token file {token_path} exists but is empty; remove it or set GUILDHOUSE_TOKEN explicitly"
    )


def ensure_initialized(data_dir: Path | str) -> Config:
    data_dir = ensure_data_dir(Path(data_dir))
    workspace = data_dir / "workspace"
    workspace.mkdir(parents=True, exist_ok=True)
    config_path = data_dir / "guildhouse.toml"
    if not config_path.exists():
        atomic_write_private(config_path, DEFAULT_CONFIG_TOML)
    ensure_token(data_dir)
    return load_config(data_dir)


def load_config(data_dir: Path | str, env: dict[str, str] | None = None) -> Config:
    env = dict(os.environ) if env is None else env
    data_dir = Path(data_dir).expanduser()
    config_path = data_dir / "guildhouse.toml"
    raw: dict[str, Any] = {}
    if config_path.exists():
        try:
            raw = tomllib.loads(config_path.read_text(encoding="utf-8"))
        except tomllib.TOMLDecodeError as exc:
            raise ConfigError(f"invalid guildhouse.toml: {exc}") from exc
    cfg = _parse_config(data_dir, raw)
    cfg.config_path = config_path if config_path.exists() else None

    token_path = data_dir / "token"
    token_file = token_path.read_text(encoding="utf-8").strip() if token_path.exists() else ""
    cfg.token = env.get("GUILDHOUSE_TOKEN") or token_file

    if "GUILDHOUSE_HOST" in env:
        cfg.host = env["GUILDHOUSE_HOST"]
    if "GUILDHOUSE_PORT" in env:
        try:
            cfg.port = int(env["GUILDHOUSE_PORT"])
        except ValueError as exc:
            raise ConfigError("GUILDHOUSE_PORT must be an integer") from exc
    cfg.allow_remote = env.get("GUILDHOUSE_ALLOW_REMOTE") == "1"
    retry_raw = env.get("GUILDHOUSE_OUTBOX_RETRY_S")
    if retry_raw is not None:
        try:
            value = float(retry_raw)
        except ValueError as exc:
            raise ConfigError("GUILDHOUSE_OUTBOX_RETRY_S must be a number") from exc
        if not math.isfinite(value):
            raise ConfigError("GUILDHOUSE_OUTBOX_RETRY_S must be a finite number")
        cfg.outbox_retry_base_s = max(0.0, value)
    drain_raw = env.get("GUILDHOUSE_DRAIN_SECONDS")
    if drain_raw is not None:
        try:
            value = float(drain_raw)
        except ValueError as exc:
            raise ConfigError("GUILDHOUSE_DRAIN_SECONDS must be a number") from exc
        if not math.isfinite(value):
            raise ConfigError("GUILDHOUSE_DRAIN_SECONDS must be a finite number")
        cfg.drain_s = max(0.0, value)
    gateway_wait_raw = env.get("GUILDHOUSE_GATEWAY_WAIT_S")
    if gateway_wait_raw is not None:
        try:
            value = float(gateway_wait_raw)
        except ValueError as exc:
            raise ConfigError("GUILDHOUSE_GATEWAY_WAIT_S must be a number") from exc
        if not math.isfinite(value):
            raise ConfigError("GUILDHOUSE_GATEWAY_WAIT_S must be a finite number")
        cfg.gateway_wait_s = min(600.0, max(0.0, value))

    workspace_override = env.get("GUILDHOUSE_WORKSPACE")
    if workspace_override:
        cfg.workspace = Path(workspace_override).expanduser().resolve()
    else:
        cfg.workspace = cfg.workspace.resolve()
    return cfg


def is_loopback_host(host: str) -> bool:
    return host in {"127.0.0.1", "localhost", "::1", "[::1]"}

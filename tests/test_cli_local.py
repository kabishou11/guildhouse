from __future__ import annotations

import json
import os
import stat

from typer.testing import CliRunner

from guildhouse import __version__
from guildhouse.cli import app

runner = CliRunner()


def test_help_and_version():
    res = runner.invoke(app, ["--help"])
    assert res.exit_code == 0 and "assign" in res.output and "prove" in res.output
    res = runner.invoke(app, ["version"])
    assert res.exit_code == 0 and __version__ in res.output
    res = runner.invoke(app, ["agent", "--help"])
    assert res.exit_code == 0 and "new" in res.output


def test_init_creates_private_layout_and_token(tmp_path):
    target = tmp_path / "gh"
    res = runner.invoke(app, ["--data", str(target), "init"])
    assert res.exit_code == 0, res.output
    token_file = target / "token"
    assert token_file.exists()
    mode = stat.S_IMODE(os.stat(token_file).st_mode)
    assert mode == 0o600, oct(mode)
    token = token_file.read_text().strip()
    assert len(token) >= 32
    assert (target / "guildhouse.toml").exists()
    assert (target / "workspace").is_dir()
    res = runner.invoke(app, ["--data", str(target), "--no-token" if False else "token"])
    assert res.exit_code == 0 and res.output.strip() == token
    # init is idempotent and keeps the same token
    runner.invoke(app, ["--data", str(target), "init"])
    assert token_file.read_text().strip() == token


def test_prove_command_json(tmp_path):
    res = runner.invoke(app, ["--data", str(tmp_path / "gh"), "prove", "--json"])
    assert res.exit_code == 0, res.output
    data = json.loads(res.output)
    assert data["passed"] == data["total"] == 18
    assert all(r["ok"] for r in data["results"])
    res = runner.invoke(app, ["--data", str(tmp_path / "gh"), "prove", "--only", "search_cjk_english"])
    assert res.exit_code == 0 and "1/1" in res.output


def test_http_command_without_server_fails_helpfully(tmp_path):
    target = tmp_path / "gh"
    runner.invoke(app, ["--data", str(target), "init"])
    res = runner.invoke(app, ["--data", str(target), "--url", "http://127.0.0.1:9", "status"])
    assert res.exit_code == 1
    assert "Cannot reach Guildhouse" in res.output

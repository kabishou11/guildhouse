from __future__ import annotations

import asyncio
import json
import os
import sys
import time
import webbrowser
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import httpx
import typer
from rich.console import Console
from rich.panel import Panel
from rich.table import Table

from . import __version__
from .config import ConfigError, ensure_initialized, load_config
from .state import AppState

app = typer.Typer(add_completion=False, no_args_is_help=True, help="Guildhouse — long-lived agents. Bounded delegation. Receipts for everything.")
agent_app = typer.Typer(no_args_is_help=True, help="Manage long-lived agents and their charters.")
team_app = typer.Typer(no_args_is_help=True, help="Reporting lines and collaboration groups.")
topic_app = typer.Typer(no_args_is_help=True, help="Topics: durable cross-agent coordination records.")
schedule_app = typer.Typer(no_args_is_help=True, help="Cron schedules that wake agents with durable messages.")
trigger_app = typer.Typer(no_args_is_help=True, help="Webhook and GitHub triggers that wake agents.")
run_app = typer.Typer(no_args_is_help=True, help="Inspect and cancel runs.")
approvals_app = typer.Typer(no_args_is_help=True, help="Human approval inbox.")
msg_app = typer.Typer(no_args_is_help=True, help="Durable messages to agents.")
audit_app = typer.Typer(no_args_is_help=True, help="Hash-chained audit log.")
gateway_app = typer.Typer(no_args_is_help=True, help="Scoped API keys for the /v1 model-shaped gateway ingress.")
app.add_typer(agent_app, name="agent")
app.add_typer(team_app, name="team")
app.add_typer(topic_app, name="topic")
app.add_typer(schedule_app, name="schedule")
app.add_typer(trigger_app, name="trigger")
app.add_typer(run_app, name="run")
app.add_typer(approvals_app, name="approvals")
app.add_typer(msg_app, name="msg")
app.add_typer(audit_app, name="audit")
app.add_typer(gateway_app, name="gateway")

console = Console()


@dataclass
class CliCtx:
    data: Path
    url: str
    json_out: bool


@app.callback()
def _root(
    ctx: typer.Context,
    data: str = typer.Option(None, "--data", envvar="GUILDHOUSE_DATA", help="Data directory (default: ~/.guildhouse)."),
    url: str = typer.Option(None, "--url", envvar="GUILDHOUSE_URL", help="Server URL for control commands (default: from config)."),
    as_json: bool = typer.Option(False, "--json", help="Print raw JSON."),
) -> None:
    ctx.obj = CliCtx(data=Path(data).expanduser() if data else Path("~/.guildhouse").expanduser(), url=url or "", json_out=as_json)


# ------------------------------------------------------------------ helpers
def _emit_json(obj: Any) -> None:
    typer.echo(json.dumps(obj, ensure_ascii=False, indent=2, default=str))


def _api(ctx: typer.Context) -> tuple[httpx.Client, str, str]:
    c: CliCtx = ctx.obj
    cfg = load_config(c.data) if (c.data / "guildhouse.toml").exists() else None
    token = os.environ.get("GUILDHOUSE_TOKEN") or (cfg.token if cfg else "")
    base = c.url or f"http://127.0.0.1:{cfg.port if cfg else 8787}"
    if not token:
        console.print(f"[red]No API token found in {c.data}.[/red] Run [bold]guild init[/bold] or pass [bold]--data[/bold].")
        raise typer.Exit(1)
    client = httpx.Client(base_url=base, headers={"Authorization": f"Bearer {token}"}, timeout=120.0)
    return client, base, token


def _call(ctx: typer.Context, method: str, path: str, *, expect: tuple[int, ...] = (200, 201), **kwargs: Any) -> Any:
    client, base, _ = _api(ctx)
    try:
        with client:
            resp = client.request(method, path, **kwargs)
    except httpx.ConnectError:
        console.print(
            f"[red]Cannot reach Guildhouse at {base}.[/red]\nStart it with [bold]guild serve[/bold] or [bold]guild demo[/bold] "
            "(or point --url / GUILDHOUSE_URL at a running instance)."
        )
        raise typer.Exit(1) from None
    if resp.status_code not in expect:
        detail = resp.text
        try:
            j = resp.json()
            detail = j.get("error", {}).get("message") or j.get("detail") or detail
        except ValueError:
            pass
        console.print(f"[red]HTTP {resp.status_code}[/red]: {detail}")
        raise typer.Exit(1)
    try:
        return resp.json()
    except ValueError:
        return resp.text


def _server_hint(args: str = "") -> str:
    return f"[dim]guild {args}[/dim]"


def _status_style(status: str) -> str:
    return {
        "completed": "green",
        "partial": "yellow",
        "failed": "red",
        "cancelled": "dim",
        "running": "cyan",
        "queued": "blue",
        "waiting_approval": "magenta",
        "waiting_children": "magenta",
    }.get(status, "white")


def _prep_state(data_dir: Path, *, with_demo_scripts: bool = True) -> tuple[AppState, Any]:
    cfg = ensure_initialized(data_dir)
    state = AppState(cfg, mock_scripts=_scripts() if with_demo_scripts else None)
    return state, cfg


def _scripts() -> dict:
    from .demo import build_demo_scripts

    return build_demo_scripts()


# --------------------------------------------------------------- local cmds
@app.command()
def version() -> None:
    """Print the Guildhouse version."""
    typer.echo(__version__)


@app.command()
def init(
    ctx: typer.Context,
    show_token: bool = typer.Option(True, "--token/--no-token", help="Print the generated owner token."),
) -> None:
    """Create data directory, workspace, token and a starter guildhouse.toml."""
    c: CliCtx = ctx.obj
    cfg = ensure_initialized(c.data)
    panel = [
        f"[bold]Data[/bold]       {cfg.data_dir}",
        f"[bold]Workspace[/bold]  {cfg.workspace}",
        f"[bold]Config[/bold]     {cfg.data_dir / 'guildhouse.toml'}",
        "",
        "Next:",
        "  [bold]guild demo[/bold]      zero-key guided demo with a scripted offline model",
        "  [bold]guild serve[/bold]     start the control plane + WebUI on 127.0.0.1:8787",
        "  [bold]guild prove[/bold]     run the 18-scenario invariant suite",
    ]
    if show_token:
        panel += ["", f"[bold]Owner token[/bold]  [yellow]{cfg.token}[/yellow]"]
    console.print(Panel("\n".join(panel), title="Guildhouse initialised", border_style="green"))


@app.command()
def token(ctx: typer.Context) -> None:
    """Print the owner token for this data directory."""
    c: CliCtx = ctx.obj
    cfg = load_config(c.data)
    if not cfg.token:
        console.print("[red]No token yet.[/red] Run [bold]guild init[/bold].")
        raise typer.Exit(1)
    typer.echo(cfg.token)


@app.command()
def serve(
    ctx: typer.Context,
    host: str = typer.Option(None, help="Bind host (default from guildhouse.toml: 127.0.0.1)."),
    port: int = typer.Option(None, help="Bind port (default from guildhouse.toml: 8787)."),
) -> None:
    """Start the control plane, REST/SSE API and WebUI."""
    import uvicorn

    from .api import create_app, validate_bind

    c: CliCtx = ctx.obj
    cfg = ensure_initialized(c.data)
    if "GUILDHOUSE_DRAIN_SECONDS" not in os.environ:
        cfg.drain_s = 10.0
    bind_host = host or cfg.host
    bind_port = port or cfg.port
    try:
        validate_bind(bind_host, cfg.allow_remote)
    except ConfigError as exc:
        console.print(f"[red]{exc}[/red]")
        raise typer.Exit(1) from None
    state = AppState(cfg, mock_scripts=_scripts())
    display_host = "127.0.0.1" if bind_host in ("0.0.0.0", "::") else bind_host
    console.print(f"[green]Guildhouse[/green] listening on [bold]http://{display_host}:{bind_port}[/bold]")
    console.print(f"Owner token: [yellow]{cfg.token}[/yellow]  (also stored in {cfg.token_path})")
    if not cfg.allow_remote and bind_host not in ("127.0.0.1", "localhost", "::1"):
        pass
    uvicorn.run(create_app(state), host=bind_host, port=bind_port, log_level="warning")


@app.command()
def demo(
    ctx: typer.Context,
    host: str = typer.Option(None, help="Bind host (default 127.0.0.1)."),
    port: int = typer.Option(8787, help="Port for the demo server."),
    open_browser: bool = typer.Option(False, "--open", help="Open the WebUI in your browser."),
    no_serve: bool = typer.Option(False, "--no-serve", help="Seed the demo and print ids without starting a server."),
) -> None:
    """Zero-key guided demo: seeded workspace, scripted agents, a live delegation and an approval."""
    import uvicorn

    from .api import create_app, validate_bind
    from .demo import prepare_demo

    c: CliCtx = ctx.obj
    demo_dir = c.data / "demo"
    cfg = ensure_initialized(demo_dir)
    if "GUILDHOUSE_DRAIN_SECONDS" not in os.environ:
        cfg.drain_s = 10.0
    state = AppState(cfg, mock_scripts=_scripts())
    out = prepare_demo(state)
    url = f"http://127.0.0.1:{port}"
    if no_serve:
        _emit_json({"data_dir": str(cfg.data_dir), "url": url, "token": cfg.token, **out})
        state.db.close()
        return
    bind_host = host or "127.0.0.1"
    try:
        validate_bind(bind_host, cfg.allow_remote)
    except ConfigError as exc:
        console.print(f"[red]{exc}[/red]")
        raise typer.Exit(1) from None
    console.print(
        Panel(
            "\n".join(
                [
                    f"WebUI     [bold cyan]{url}[/bold cyan]",
                    f"Owner token [yellow]{cfg.token}[/yellow]",
                    "",
                    "The demo run starts automatically in the background:",
                    "  1. chief delegates to scout + auditor in parallel",
                    "  2. auditor asks for approval to read secrets/prod.env",
                    "  3. open Approvals ([bold]A[/bold]) → approve → the run resumes and publishes review.md",
                    "",
                    f"Run id: {out['run_id']}",
                    f"Data:   {cfg.data_dir}",
                ]
            ),
            title="Guildhouse demo — offline (mock provider, no keys needed)",
            border_style="cyan",
        )
    )
    if open_browser:
        webbrowser.open(url)
    uvicorn.run(create_app(state), host=bind_host, port=port, log_level="warning")


@app.command()
def prove(
    ctx: typer.Context,
    only: str = typer.Option(None, "--only", help="Comma-separated scenario names."),
    json_out: bool = typer.Option(False, "--json", help="Print raw JSON."),
) -> None:
    """Run the deterministic invariant suite (18 scenarios, offline mock provider)."""
    from .prove import run_proofs

    c: CliCtx = ctx.obj
    from .prove import SCENARIOS

    selected = [s.strip() for s in only.split(",") if s.strip()] if only else None
    if selected:
        known = {name for name, _ in SCENARIOS}
        unknown = [s for s in selected if s not in known]
        if unknown:
            console.print(f"[red]Unknown scenario(s):[/red] {', '.join(unknown)}\nAvailable: {', '.join(sorted(known))}")
            raise typer.Exit(1)
    results = asyncio.run(run_proofs(only=selected))
    ok_count = sum(1 for r in results if r.ok)
    if c.json_out or json_out:
        _emit_json({"passed": ok_count, "total": len(results), "results": [r.__dict__ for r in results]})
    else:
        table = Table(title=f"guild prove — {ok_count}/{len(results)} invariants hold", show_lines=False)
        table.add_column("", width=2)
        table.add_column("Scenario", style="bold")
        table.add_column("ms", justify="right", style="dim")
        table.add_column("Evidence")
        for r in results:
            mark = "[green]✓[/green]" if r.ok else "[red]✗[/red]"
            detail = r.detail if r.ok else f"[red]{r.detail}[/red]"
            table.add_row(mark, r.name, str(r.ms), detail)
        console.print(table)
    if ok_count != len(results):
        raise typer.Exit(1)


@app.command()
def mcp(ctx: typer.Context) -> None:
    """Run the MCP stdio server (needs the optional extra: pip install 'guildhouse[mcp]')."""
    c: CliCtx = ctx.obj
    try:
        from .mcp_server import run_stdio

        run_stdio(c.data, c.url or None)
    except ImportError as exc:
        console.print(
            f"[red]MCP extra is not installed:[/red] {exc}\nInstall it with: [bold]uv pip install 'guildhouse\\[mcp]'[/bold]"
        )
        raise typer.Exit(1) from None


# --------------------------------------------------------------- HTTP cmds
@app.command()
def status(ctx: typer.Context) -> None:
    """Show guild totals, active runs and pending approvals."""
    data = _call(ctx, "GET", "/api/v1/overview")
    if ctx.obj.json_out:
        _emit_json(data)
        return
    t = data["totals"]
    table = Table(title="Guildhouse — overview", show_header=False, box=None)
    table.add_column(style="bold")
    table.add_column()
    table.add_row("Agents", f"{t['agents']} ({t['agents_active']} active)")
    table.add_row("Runs", f"{t['runs_total']} total, {t['runs_active']} active")
    table.add_row("Pending approvals", "[magenta]" + str(t["pending_approvals"]) + "[/magenta]" if t["pending_approvals"] else "0")
    table.add_row("Spend", f"${t['spend_usd']:.4f}")
    console.print(table)
    runs = data["recent_runs"][:8]
    if runs:
        rt = Table(title="Recent runs")
        rt.add_column("run", style="dim")
        rt.add_column("agent", style="bold")
        rt.add_column("status")
        rt.add_column("cost", justify="right")
        rt.add_column("goal")
        for r in runs:
            rt.add_row(r["id"], r["agent_name"], f"[{_status_style(r['status'])}]{r['status']}[/{_status_style(r['status'])}]", f"${r['cost_usd']:.4f}", r["goal"][:60])
        console.print(rt)
    if t["pending_approvals"]:
        console.print("[magenta]Needs you:[/magenta] run [bold]guild approvals ls[/bold]")


def _print_agent(a: dict[str, Any]) -> None:
    ch = a["charter"]
    console.print(
        Panel(
            "\n".join(
                [
                    f"[bold]{a['name']}[/bold] — {a['title']}  [{_status_style('completed') if a['status'] == 'active' else 'dim'}]{a['status']}[/]  charter v{a['version']}",
                    f"[dim]{ch['identity']}[/dim]",
                    "",
                    f"[bold]Domain[/bold]  {ch['domain']}",
                    f"[bold]Scope[/bold]   {ch['scope']}",
                    f"[bold]Model[/bold]   {ch['model']}",
                    f"[bold]Tools[/bold]   {', '.join(ch['tools'])}",
                    f"[bold]Delegates[/bold] {', '.join(ch['delegates'].get('roles') or []) or '—'} (depth {ch['delegates'].get('max_depth')}, parallel {ch['delegates'].get('max_parallel')}, max {ch['delegates'].get('max_dispatches')})",
                    f"[bold]Budget[/bold]  ${ch['budget'].get('max_cost_usd')} cap · {ch['budget'].get('max_turns')} turns · {ch['budget'].get('max_wall_s')}s wall",
                    f"[bold]Stats[/bold]   {a['stats']['runs_total']} runs · ${a['stats']['spend_usd']:.4f} spent",
                ]
            ),
            title=f"agent:{a['name']}",
            border_style="green" if a["status"] == "active" else "dim",
        )
    )


@agent_app.command("ls")
def agent_ls(ctx: typer.Context) -> None:
    """List agents."""
    data = _call(ctx, "GET", "/api/v1/agents")
    if ctx.obj.json_out:
        _emit_json(data)
        return
    table = Table(title="Agents")
    table.add_column("name", style="bold")
    table.add_column("title")
    table.add_column("status")
    table.add_column("model")
    table.add_column("delegates")
    table.add_column("runs", justify="right")
    table.add_column("spend", justify="right")
    for a in data["agents"]:
        ch = a["charter"]
        table.add_row(
            a["name"], a["title"], a["status"], ch["model"],
            ", ".join(ch["delegates"].get("roles") or []) or "—",
            str(a["stats"]["runs_total"]), f"${a['stats']['spend_usd']:.4f}",
        )
    console.print(table)
    if not data["agents"]:
        console.print("[dim]No agents yet. Create one with `guild agent new` or run `guild demo`.[/dim]")


@agent_app.command("show")
def agent_show(ctx: typer.Context, name: str = typer.Argument(..., help="Agent name or id.")) -> None:
    """Show an agent's charter, stats, recent runs and messages."""
    data = _call(ctx, "GET", f"/api/v1/agents/{name}")
    if ctx.obj.json_out:
        _emit_json(data)
        return
    _print_agent(data)
    if data["recent_runs"]:
        table = Table(title="Recent runs")
        table.add_column("run", style="dim")
        table.add_column("status")
        table.add_column("goal")
        for r in data["recent_runs"][:8]:
            table.add_row(r["id"], f"[{_status_style(r['status'])}]{r['status']}[/{_status_style(r['status'])}]", r["goal"][:70])
        console.print(table)


@agent_app.command("new")
def agent_new(
    ctx: typer.Context,
    name: str = typer.Argument(..., help="Slug name (lowercase letters, digits, dashes)."),
    title: str = typer.Option(None, help="Display title."),
    identity: str = typer.Option("A careful long-lived specialist.", help="Identity statement."),
    domain: str = typer.Option("Read-only code review.", help="Domain of responsibility."),
    scope: str = typer.Option("Inspect files in scope and report evidence; never edit the workspace.", help="Scope statement."),
    instructions: str = typer.Option("", help="Extra operating instructions."),
    model: str = typer.Option("mock/demo-scout", help="Model as <provider>/<model>."),
    tools: str = typer.Option("list_files,read_file,search_text", help="Comma-separated tools."),
    roles: str = typer.Option("", help="Comma-separated agent names this agent may delegate to."),
    allow: str = typer.Option("", help="Comma-separated agent names this agent may message."),
    max_depth: int = typer.Option(1, min=0, max=2),
    max_parallel: int = typer.Option(2, min=1, max=4),
    max_dispatches: int = typer.Option(4, min=1, max=8),
    max_turns: int = typer.Option(12, min=1, max=50),
    max_cost: float = typer.Option(2.0, help="Per-assignment budget cap in USD."),
    max_wall_s: int = typer.Option(300, min=5, max=3600),
) -> None:
    """Create an agent with charter version 1."""
    tool_list = [t.strip() for t in tools.split(",") if t.strip()]
    role_list = [r.strip() for r in roles.split(",") if r.strip()]
    allow_list = [a.strip() for a in allow.split(",") if a.strip()]
    charter = {
        "identity": identity,
        "domain": domain,
        "scope": scope,
        "instructions": instructions,
        "model": model,
        "tools": tool_list,
        "delegates": {"roles": role_list, "max_parallel": max_parallel, "max_depth": max_depth, "max_dispatches": max_dispatches},
        "messaging": {"allow": allow_list},
        "budget": {"max_turns": max_turns, "max_cost_usd": max_cost, "max_wall_s": max_wall_s, "max_output_tokens": 2048},
    }
    payload: dict[str, Any] = {"name": name, "charter": charter}
    if title:
        payload["title"] = title
    data = _call(ctx, "POST", "/api/v1/agents", json=payload)
    if ctx.obj.json_out:
        _emit_json(data)
        return
    console.print(f"[green]Created agent[/green] [bold]{data['name']}[/bold] (charter v{data['version']}).")
    _print_agent(data)


@agent_app.command("pause")
def agent_pause(ctx: typer.Context, name: str = typer.Argument(...)) -> None:
    """Pause an agent (queued work stays queued until resumed)."""
    data = _call(ctx, "PATCH", f"/api/v1/agents/{name}", json={"status": "paused"})
    console.print(f"Paused [bold]{data['name']}[/bold]." if not ctx.obj.json_out else json.dumps(data))


@agent_app.command("resume")
def agent_resume(ctx: typer.Context, name: str = typer.Argument(...)) -> None:
    """Resume a paused agent."""
    data = _call(ctx, "PATCH", f"/api/v1/agents/{name}", json={"status": "active"})
    console.print(f"Resumed [bold]{data['name']}[/bold]." if not ctx.obj.json_out else json.dumps(data))


@app.command()
def assign(
    ctx: typer.Context,
    agent: str = typer.Argument(..., help="Agent name."),
    goal: str = typer.Argument(..., help="What the agent should do."),
    budget: float = typer.Option(None, "--budget", help="Tree budget cap in USD (<= charter cap)."),
    wait: bool = typer.Option(False, "--wait", help="Wait for the run to finish (approve in another shell if asked)."),
    timeout: int = typer.Option(180, "--timeout", help="Seconds to wait with --wait."),
) -> None:
    """Assign work to a long-lived agent."""
    payload: dict[str, Any] = {"goal": goal}
    if budget is not None:
        payload["budget_usd"] = budget
    out = _call(ctx, "POST", f"/api/v1/agents/{agent}/assign", json=payload)
    if not wait:
        if ctx.obj.json_out:
            _emit_json(out)
        else:
            console.print(f"[green]Assigned.[/green] run [bold]{out['run_id']}[/bold]  session {out['session_id']}")
            console.print(f"Follow with [bold]guild run show {out['run_id']}[/bold]")
        return
    client, _, _ = _api(ctx)
    deadline = time.monotonic() + timeout
    last_status = None
    shown_approvals: set[str] = set()
    with client:
        while time.monotonic() < deadline:
            d = client.get(f"/api/v1/runs/{out['run_id']}").json()
            run = d["run"]
            if run["status"] != last_status and not ctx.obj.json_out:
                console.print(f"[dim]status:[/dim] [{_status_style(run['status'])}]{run['status']}[/]")
                last_status = run["status"]
            for ap in d["approvals"]:
                if ap["status"] == "pending" and ap["id"] not in shown_approvals:
                    shown_approvals.add(ap["id"])
                    if not ctx.obj.json_out:
                        console.print(f"[magenta]Waiting for approval[/magenta] {ap['id']}: {ap['request'].get('summary')}  →  [bold]guild approvals approve {ap['id']}[/bold]")
            if run["status"] in ("completed", "partial", "failed", "cancelled"):
                if ctx.obj.json_out:
                    _emit_json(d)
                else:
                    console.print(f"[bold]Finished:[/bold] [{_status_style(run['status'])}]{run['status']}[/] ({run['termination_reason']}) cost ${run['cost_usd']:.4f}")
                    if run["summary"]:
                        console.print(run["summary"])
                    for a in d["artifacts"]:
                        console.print(f"[green]Artifact[/green] {a['name']} ({a['size_bytes']} B)  id={a['id']}")
                return
            time.sleep(0.4)
    console.print(f"[yellow]Timed out waiting.[/yellow] Check [bold]guild run show {out['run_id']}[/bold].")
    raise typer.Exit(2)


@run_app.command("ls")
def run_ls(
    ctx: typer.Context,
    limit: int = typer.Option(20, min=1, max=200),
    agent: str = typer.Option(None, "--agent"),
    status: str = typer.Option(None, "--status"),
) -> None:
    """List recent runs."""
    params: dict[str, Any] = {"limit": limit}
    if agent:
        params["agent_id"] = agent
    if status:
        params["status"] = status
    data = _call(ctx, "GET", "/api/v1/runs", params=params)
    if ctx.obj.json_out:
        _emit_json(data)
        return
    table = Table(title="Runs")
    table.add_column("run", style="dim")
    table.add_column("agent", style="bold")
    table.add_column("status")
    table.add_column("cost", justify="right")
    table.add_column("turns", justify="right")
    table.add_column("goal")
    for r in data["runs"]:
        st = r["status"]
        table.add_row(r["id"], r["agent_name"], f"[{_status_style(st)}]{st}[/{_status_style(st)}]", f"${r['cost_usd']:.4f}", str(r["turns"]), r["goal"][:64])
    console.print(table)


@run_app.command("show")
def run_show(ctx: typer.Context, run_id: str = typer.Argument(...)) -> None:
    """Show a run tree, events summary, evidence, artifacts, approvals and budget."""
    d = _call(ctx, "GET", f"/api/v1/runs/{run_id}")
    if ctx.obj.json_out:
        _emit_json(d)
        return
    run = d["run"]
    st = run["status"]
    console.print(
        Panel(
            "\n".join(
                [
                    f"[bold]{run['id']}[/bold] — [{_status_style(st)}]{st}[/] ({run['termination_reason'] or 'in progress'})",
                    f"[bold]Agent[/bold]  {run['agent_name']} · charter v{run.get('charter_version', '?')} · depth {run['depth']}",
                    f"[bold]Goal[/bold]   {run['goal']}",
                    f"[bold]Cost[/bold]   ${run['cost_usd']:.4f}  ·  turns {run['turns']}  ·  budget ${d['session']['budget']['spent_usd']:.4f} / ${d['session']['budget']['cap_usd']:.2f}",
                    (f"[bold]Summary[/bold]\n{run['summary']}" if run.get("summary") else ""),
                    (f"[red]Error[/red] {run['error']}" if run.get("error") else ""),
                ]
            ).strip(),
            title="run",
            border_style=_status_style(st),
        )
    )
    tree = Table(title="Run tree")
    tree.add_column("depth", justify="right")
    tree.add_column("agent", style="bold")
    tree.add_column("run", style="dim")
    tree.add_column("status")
    tree.add_column("cost", justify="right")
    for r in d["tree"]:
        s = r["status"]
        tree.add_row("  " * r["depth"] + str(r["depth"]), r["agent_name"], r["id"], f"[{_status_style(s)}]{s}[/{_status_style(s)}]", f"${r['cost_usd']:.4f}")
    console.print(tree)
    if d["approvals"]:
        at = Table(title="Approvals")
        at.add_column("id")
        at.add_column("status")
        at.add_column("request")
        at.add_column("decision")
        for a in d["approvals"]:
            at.add_row(a["id"], a["status"], str(a["request"].get("summary", "")), a["decision_reason"] or "")
        console.print(at)
    if d["evidence"]:
        et = Table(title=f"Evidence ({len(d['evidence'])})")
        et.add_column("path", style="bold")
        et.add_column("lines")
        et.add_column("excerpt")
        for e in d["evidence"][:16]:
            et.add_row(e["path"], f"{e['line_start']}-{e['line_end']}", e["excerpt"].replace("\n", " ")[:90])
        console.print(et)
    for a in d["artifacts"]:
        console.print(f"[green]Artifact[/green] {a['name']} · {a['size_bytes']} B · sha256 {a['sha256'][:16]}… · [dim]{a['id']}[/dim]")
    if run["flags"]:
        console.print("[magenta]Untrusted flags:[/magenta] " + ", ".join(sorted({f.get("pattern", "?") for f in run["flags"]})))
    if st not in ("completed", "partial", "failed", "cancelled"):
        console.print(f"[dim]Live: WebUI run page, or `guild run cancel {run['id']}` to stop.[/dim]")


@run_app.command("cancel")
def run_cancel(ctx: typer.Context, run_id: str = typer.Argument(...)) -> None:
    """Cancel a run and its active descendants."""
    data = _call(ctx, "POST", f"/api/v1/runs/{run_id}/cancel")
    if ctx.obj.json_out:
        _emit_json(data)
    else:
        console.print(f"[yellow]Cancelled[/yellow] {len(data['cancelled_ids'])} run(s): {', '.join(data['cancelled_ids'])}")


@approvals_app.command("ls")
def approvals_ls(ctx: typer.Context) -> None:
    """List pending approvals."""
    data = _call(ctx, "GET", "/api/v1/approvals", params={"status": "pending"})
    if ctx.obj.json_out:
        _emit_json(data)
        return
    rows = data["approvals"]
    if not rows:
        console.print("[green]No pending approvals.[/green]")
        return
    table = Table(title="Pending approvals")
    table.add_column("id", style="bold magenta")
    table.add_column("agent")
    table.add_column("request")
    table.add_column("run", style="dim")
    table.add_column("created", style="dim")
    for a in rows:
        table.add_row(a["id"], a["agent_name"], a["request"].get("summary", ""), a["run_id"], a["created_at"])
    console.print(table)


def _decide(ctx: typer.Context, approval_id: str, decision: str, reason: str) -> None:
    data = _call(ctx, "POST", f"/api/v1/approvals/{approval_id}/decision", json={"decision": decision, "reason": reason or ""})
    if ctx.obj.json_out:
        _emit_json(data)
    else:
        verb = {"approve": "Approved", "deny": "Denied"}[decision]
        console.print(f"[green]{verb}[/green] {approval_id}; run {data['run_id']} requeued.")


@approvals_app.command("approve")
def approvals_approve(ctx: typer.Context, approval_id: str = typer.Argument(...), reason: str = typer.Option("", "--reason")) -> None:
    """Approve a pending request. The suspended run resumes from its checkpoint."""
    _decide(ctx, approval_id, "approve", reason)


@approvals_app.command("deny")
def approvals_deny(ctx: typer.Context, approval_id: str = typer.Argument(...), reason: str = typer.Option("", "--reason")) -> None:
    """Deny a pending request. The run resumes and receives an honest tool error."""
    _decide(ctx, approval_id, "deny", reason)


@msg_app.command("send")
def msg_send(ctx: typer.Context, agent: str = typer.Argument(...), body: str = typer.Argument(...), subject: str = typer.Option("", "--subject")) -> None:
    """Queue a durable message that starts a run for an idle agent."""
    data = _call(ctx, "POST", "/api/v1/messages", json={"to": agent, "body": body, "subject": subject})
    if ctx.obj.json_out:
        _emit_json(data)
    else:
        console.print(f"[green]Queued[/green] {data['id']} for [bold]{agent}[/bold].")


@msg_app.command("ls")
def msg_ls(ctx: typer.Context, agent: str = typer.Argument(...)) -> None:
    """Show recent messages for an agent."""
    data = _call(ctx, "GET", f"/api/v1/agents/{agent}")
    if ctx.obj.json_out:
        _emit_json(data.get("recent_messages", []))
        return
    table = Table(title=f"Messages — {agent}")
    table.add_column("created", style="dim")
    table.add_column("from")
    table.add_column("status")
    table.add_column("subject")
    table.add_column("body")
    for m in data.get("recent_messages", [])[:20]:
        table.add_row(m["created_at"], m["sender_kind"], m["status"], m["subject"][:30], m["body"].replace("\n", " ")[:70])
    console.print(table)


@app.command()
def search(
    ctx: typer.Context,
    query: str = typer.Argument(...),
    agent: str = typer.Option(None, "--agent"),
    kind: str = typer.Option(None, "--kind", help="message | report | artifact"),
    limit: int = typer.Option(20, min=1, max=50),
) -> None:
    """Full-text search across messages, reports and artifacts (CJK-friendly)."""
    params: dict[str, Any] = {"q": query, "limit": limit}
    if agent:
        params["agent_id"] = agent
    if kind:
        params["kind"] = kind
    data = _call(ctx, "GET", "/api/v1/search", params=params)
    if ctx.obj.json_out:
        _emit_json(data)
        return
    rows = data["results"]
    if not rows:
        console.print("[dim]No matches.[/dim]")
        return
    for h in rows:
        console.print(f"[bold]{h['kind']}[/bold] · {h['agent_name']} · {h['title'][:80]} [dim]({h['ref_id']})[/dim]")
        console.print(f"  {h['snippet']}\n")


@app.command()
def usage(ctx: typer.Context, group_by: str = typer.Option("agent", "--group-by", help="agent | model | day")) -> None:
    """Show token usage and cost from the engine's own ledger."""
    data = _call(ctx, "GET", "/api/v1/usage", params={"group_by": group_by})
    if ctx.obj.json_out:
        _emit_json(data)
        return
    t = data["totals"]
    console.print(f"[bold]Total[/bold] ${t['cost_usd']:.4f} · {t['calls']} calls · {t['prompt_tokens']} in / {t['completion_tokens']} out tokens")
    table = Table(title=f"Usage by {group_by}")
    table.add_column("key", style="bold")
    table.add_column("label")
    table.add_column("calls", justify="right")
    table.add_column("in", justify="right")
    table.add_column("out", justify="right")
    table.add_column("cost", justify="right")
    for r in data["rows"]:
        table.add_row(str(r["key"]), str(r.get("label") or ""), str(r["calls"]), str(r["prompt_tokens"]), str(r["completion_tokens"]), f"${r['cost_usd']:.4f}")
    console.print(table)


@audit_app.command("verify")
def audit_verify(ctx: typer.Context) -> None:
    """Recompute the hash chain over the audit log."""
    data = _call(ctx, "GET", "/api/v1/audit/verify")
    if ctx.obj.json_out:
        _emit_json(data)
        return
    if data["ok"]:
        console.print(f"[green]Audit chain valid[/green] — {data['checked']} entries, head {data['head_hash'][:16]}…")
    else:
        console.print(f"[red]Audit chain INVALID[/red] — {data}")
        raise typer.Exit(1)


@audit_app.command("ls")
def audit_ls(ctx: typer.Context, limit: int = typer.Option(30, min=1, max=500)) -> None:
    """List recent audit entries."""
    data = _call(ctx, "GET", "/api/v1/audit", params={"limit": limit})
    if ctx.obj.json_out:
        _emit_json(data)
        return
    table = Table(title="Audit log")
    table.add_column("seq", justify="right")
    table.add_column("ts", style="dim")
    table.add_column("actor")
    table.add_column("action", style="bold")
    table.add_column("subject")
    for e in data["entries"]:
        table.add_row(str(e["seq"]), e["ts"], e["actor"], e["action"], f"{e['subject_type']}:{e['subject_id']}")
    console.print(table)
    console.print(f"Chain: {'[green]valid[/green]' if data['chain']['ok'] else '[red]BROKEN[/red]'} ({data['chain'].get('checked', 0)} entries)")


@audit_app.command("export")
def audit_export(ctx: typer.Context, out: str = typer.Option(None, "--out", help="Write NDJSON to a file.")) -> None:
    """Export the full audit log as NDJSON."""
    client, _, _ = _api(ctx)
    with client:
        try:
            resp = client.get("/api/v1/audit/export")
        except httpx.ConnectError:
            console.print("[red]Cannot reach the Guildhouse server.[/red]")
            raise typer.Exit(1) from None
    if resp.status_code != 200:
        console.print(f"[red]HTTP {resp.status_code}[/red]: {resp.text[:200]}")
        raise typer.Exit(1)
    if out:
        Path(out).write_text(resp.text, encoding="utf-8")
        console.print(f"Wrote {len(resp.text.splitlines())} entries to {out}")
    else:
        typer.echo(resp.text, nl=False)



# --------------------------------------------------------------- team & topics
@team_app.command("ls")
def team_ls(ctx: typer.Context) -> None:
    """Show reporting lines and collaboration groups."""
    data = _call(ctx, "GET", "/api/v1/team")
    if ctx.obj.json_out:
        _emit_json(data)
        return
    relations = data["relations"]
    rel_table = Table(title="Reporting lines")
    rel_table.add_column("id", style="dim")
    rel_table.add_column("manager", style="bold")
    rel_table.add_column("reports to them")
    if relations:
        for r in relations:
            rel_table.add_row(r["id"], r["parent_name"], r["child_name"])
    else:
        rel_table.add_row("—", "(none)", "—")
    console.print(rel_table)
    groups = data["groups"]
    grp_table = Table(title="Collaboration groups")
    grp_table.add_column("id", style="dim")
    grp_table.add_column("name", style="bold")
    grp_table.add_column("purpose")
    grp_table.add_column("members")
    for g in groups:
        grp_table.add_row(g["id"], g["name"], g["purpose"][:60], ", ".join(m["name"] for m in g["members"]) or "—")
    if not groups:
        grp_table.add_row("—", "(none)", "—", "—")
    console.print(grp_table)


@team_app.command("relate")
def team_relate(ctx: typer.Context, parent: str = typer.Argument(...), child: str = typer.Argument(...)) -> None:
    """Add a reporting line: CHILD reports to PARENT (one manager per agent, no cycles)."""
    data = _call(ctx, "POST", "/api/v1/team/relations", json={"parent": parent, "child": child})
    if ctx.obj.json_out:
        _emit_json(data)
    else:
        console.print(f"[green]{child}[/green] now reports to [bold]{parent}[/bold]." if data.get("created") else "That reporting line already exists.")


@team_app.command("unrelate")
def team_unrelate(ctx: typer.Context, relation_id: str = typer.Argument(...)) -> None:
    """Remove a reporting line by id."""
    data = _call(ctx, "DELETE", f"/api/v1/team/relations/{relation_id}")
    _emit_json(data) if ctx.obj.json_out else console.print(f"Removed reporting line {data['removed']}.")


@team_app.command("group-new")
def team_group_new(ctx: typer.Context, name: str = typer.Argument(...), purpose: str = typer.Option("", "--purpose")) -> None:
    """Create a collaboration group."""
    data = _call(ctx, "POST", "/api/v1/team/groups", json={"name": name, "purpose": purpose})
    _emit_json(data) if ctx.obj.json_out else console.print(f"[green]Created group[/green] [bold]{data['name']}[/bold] ({data['id']}).")


@team_app.command("group-del")
def team_group_del(ctx: typer.Context, group_id: str = typer.Argument(...)) -> None:
    """Delete a collaboration group."""
    data = _call(ctx, "DELETE", f"/api/v1/team/groups/{group_id}")
    _emit_json(data) if ctx.obj.json_out else console.print(f"Deleted group {data['removed']}.")


@team_app.command("group-add")
def team_group_add(ctx: typer.Context, group_id: str = typer.Argument(...), agent: str = typer.Argument(...), responsibility: str = typer.Option("", "--responsibility")) -> None:
    """Add (or update) a member of a collaboration group."""
    data = _call(ctx, "POST", f"/api/v1/team/groups/{group_id}/members", json={"agent": agent, "responsibility": responsibility})
    _emit_json(data) if ctx.obj.json_out else console.print(f"Group members: {', '.join(m['name'] for m in data['members']) or '—'}")


@team_app.command("group-rm")
def team_group_rm(ctx: typer.Context, group_id: str = typer.Argument(...), agent: str = typer.Argument(...)) -> None:
    """Remove a member from a collaboration group."""
    data = _call(ctx, "DELETE", f"/api/v1/team/groups/{group_id}/members/{agent}")
    _emit_json(data) if ctx.obj.json_out else console.print(f"Group members: {', '.join(m['name'] for m in data['members']) or '—'}")


def _print_topic(t: dict) -> None:
    b = t["brief"]
    console.print(
        Panel(
            "\n".join(
                [
                    f"[bold]{t['title']}[/bold]  [{_status_style('completed') if t['status'] == 'resolved' else _status_style('running') if t['status'] == 'active' else _status_style('partial')}]{t['status']}[/]  brief v{b['version']}",
                    f"[dim]{t['id']}[/dim] · responsible [bold]{t['responsible_name']}[/bold]",
                    "",
                    f"[bold]Purpose[/bold]     {t['purpose']}",
                    f"[bold]Completion[/bold]  {t['completion_boundary']}",
                    (f"[bold]Waiting on[/bold]  {t['waiting_on']}" if t.get("waiting_on") else ""),
                    (f"[bold]Summary[/bold]     {b['summary']}" if b.get("summary") else ""),
                    (f"[bold]Facts[/bold]       {b['facts']}" if b.get("facts") else ""),
                    (f"[bold]Next[/bold]        {b['next']}" if b.get("next") else ""),
                    (f"[bold]Limitations[/bold] {b['limitations']}" if b.get("limitations") else ""),
                ]
            ).strip(),
            title="topic",
            border_style="green" if t["status"] in ("active", "resolved") else "yellow",
        )
    )
    if t.get("participants"):
        for p in t["participants"]:
            console.print(f"  participant: [bold]{p['name']}[/bold] — {p['responsibility'] or '(no responsibility recorded)'}")
    if t.get("links"):
        for lk in t["links"]:
            console.print(f"  link #{lk['id']}: {lk['kind']} {lk['ref']} {('(' + lk['label'] + ')') if lk.get('label') else ''}")


@topic_app.command("ls")
def topic_ls(ctx: typer.Context, status: str = typer.Option(None, "--status", help="active | waiting | resolved | archived")) -> None:
    """List topics."""
    data = _call(ctx, "GET", "/api/v1/topics", params={"status": status})
    if ctx.obj.json_out:
        _emit_json(data)
        return
    table = Table(title="Topics")
    table.add_column("id", style="dim")
    table.add_column("title", style="bold")
    table.add_column("status")
    table.add_column("responsible")
    table.add_column("brief", justify="right")
    table.add_column("waiting on")
    for t in data["topics"]:
        st = t["status"]
        style = {"active": "green", "waiting": "yellow", "resolved": "cyan", "archived": "dim"}.get(st, "white")
        table.add_row(t["id"], t["title"][:48], f"[{style}]{st}[/{style}]", t["responsible_name"], f"v{t['brief_version']}", (t.get("waiting_on") or "—")[:30])
    console.print(table)
    if not data["topics"]:
        console.print("[dim]No topics yet. Create one with `guild topic new`.[/dim]")


@topic_app.command("show")
def topic_show(ctx: typer.Context, topic_id: str = typer.Argument(...)) -> None:
    """Show a topic's brief, participants, links and activity."""
    t = _call(ctx, "GET", f"/api/v1/topics/{topic_id}")
    if ctx.obj.json_out:
        _emit_json(t)
        return
    _print_topic(t)
    table = Table(title="Activity")
    table.add_column("seq", justify="right")
    table.add_column("actor")
    table.add_column("type", style="bold")
    table.add_column("detail")
    for a in t["activity"][-12:]:
        table.add_row(str(a["seq"]), a["actor"], a["type"], str(a["payload"])[:90])
    console.print(table)


@topic_app.command("new")
def topic_new(
    ctx: typer.Context,
    title: str = typer.Argument(...),
    responsible: str = typer.Option(..., "--responsible"),
    purpose: str = typer.Option(..., "--purpose"),
    completion: str = typer.Option(..., "--completion"),
    summary: str = typer.Option("", "--summary"),
    facts: str = typer.Option("", "--facts"),
    next_step: str = typer.Option("", "--next"),
    limitations: str = typer.Option("", "--limitations"),
    participant: list[str] | None = typer.Option(None, "--participant", help="NAME or NAME::responsibility (repeatable)"),  # noqa: B008
) -> None:
    """Create a topic with a responsible agent, optional participants and an initial brief."""
    participants = []
    for raw in participant or []:
        name, _, resp = raw.partition("::")
        participants.append({"agent": name.strip(), "responsibility": resp.strip()})
    payload = {
        "title": title,
        "purpose": purpose,
        "completion_boundary": completion,
        "responsible": responsible,
        "participants": participants,
        "brief": {"summary": summary, "facts": facts, "next": next_step, "limitations": limitations},
    }
    t = _call(ctx, "POST", "/api/v1/topics", json=payload)
    if ctx.obj.json_out:
        _emit_json(t)
        return
    console.print(f"[green]Created topic[/green] [bold]{t['id']}[/bold] ({t['status']}, brief v{t['brief']['version']}).")


@topic_app.command("brief")
def topic_brief(
    ctx: typer.Context,
    topic_id: str = typer.Argument(...),
    summary: str = typer.Option(None, "--summary"),
    facts: str = typer.Option(None, "--facts"),
    next_step: str = typer.Option(None, "--next"),
    limitations: str = typer.Option(None, "--limitations"),
    if_version: int = typer.Option(None, "--if-version"),
) -> None:
    """Update the versioned brief (owner or responsible agent), optionally with an optimistic version check."""
    payload = {k: v for k, v in (("summary", summary), ("facts", facts), ("next", next_step), ("limitations", limitations)) if v is not None}
    if not payload:
        console.print("[red]Provide at least one of --summary/--facts/--next/--limitations.[/red]")
        raise typer.Exit(1)
    if if_version is not None:
        payload["if_version"] = if_version
    t = _call(ctx, "POST", f"/api/v1/topics/{topic_id}/brief", json=payload)
    _emit_json(t) if ctx.obj.json_out else console.print(f"Brief updated to [bold]v{t['brief']['version']}[/bold].")


@topic_app.command("waiting")
def topic_waiting(ctx: typer.Context, topic_id: str = typer.Argument(...), waiting_on: str = typer.Argument("")) -> None:
    """Set or clear what the topic is waiting on (empty text clears it)."""
    t = _call(ctx, "POST", f"/api/v1/topics/{topic_id}/waiting", json={"waiting_on": waiting_on})
    _emit_json(t) if ctx.obj.json_out else console.print(f"Topic {t['id']} is now [bold]{t['status']}[/bold]" + (f": waiting on {t['waiting_on']}" if t.get("waiting_on") else "."))


@topic_app.command("result")
def topic_result(ctx: typer.Context, topic_id: str = typer.Argument(...), note: str = typer.Option("", "--note")) -> None:
    """Mark the current brief version as the result ready for the owner (resolves the topic)."""
    t = _call(ctx, "POST", f"/api/v1/topics/{topic_id}/result", json={"note": note})
    _emit_json(t) if ctx.obj.json_out else console.print(f"[green]Result ready[/green] at brief v{t['result_ready_version']}.")


@topic_app.command("archive")
def topic_archive(ctx: typer.Context, topic_id: str = typer.Argument(...)) -> None:
    """Archive a topic."""
    t = _call(ctx, "POST", f"/api/v1/topics/{topic_id}/archive")
    _emit_json(t) if ctx.obj.json_out else console.print(f"Archived {t['id']}.")


@topic_app.command("reopen")
def topic_reopen(ctx: typer.Context, topic_id: str = typer.Argument(...)) -> None:
    """Reopen an archived or resolved topic."""
    t = _call(ctx, "POST", f"/api/v1/topics/{topic_id}/reopen")
    _emit_json(t) if ctx.obj.json_out else console.print(f"Reopened {t['id']} (status {t['status']}, brief v{t['brief']['version']}).")


@topic_app.command("link")
def topic_link(ctx: typer.Context, topic_id: str = typer.Argument(...), kind: str = typer.Option(..., "--kind"), ref: str = typer.Option(..., "--ref"), label: str = typer.Option("", "--label")) -> None:
    """Attach a link (artifact | run | url | pr | doc | message | other) to a topic."""
    t = _call(ctx, "POST", f"/api/v1/topics/{topic_id}/links", json={"kind": kind, "ref": ref, "label": label})
    _emit_json(t) if ctx.obj.json_out else console.print(f"Linked {kind} {ref} to {t['id']}.")



# ----------------------------------------------------------- automations CLI
@schedule_app.command("ls")
def schedule_ls(ctx: typer.Context) -> None:
    """List schedules."""
    data = _call(ctx, "GET", "/api/v1/schedules")
    if ctx.obj.json_out:
        _emit_json(data)
        return
    table = Table(title="Schedules")
    table.add_column("id", style="dim")
    table.add_column("name", style="bold")
    table.add_column("agent")
    table.add_column("cron")
    table.add_column("timezone")
    table.add_column("enabled")
    table.add_column("next run (UTC)", style="dim")
    for sc in data["schedules"]:
        table.add_row(sc["id"], sc["name"], sc["agent_name"], sc["cron"], sc["timezone"], "yes" if sc["enabled"] else "no", sc["next_run_at"])
    console.print(table)


@schedule_app.command("new")
def schedule_new(
    ctx: typer.Context,
    name: str = typer.Argument(...),
    agent: str = typer.Option(..., "--agent"),
    cron: str = typer.Option(..., "--cron", help="5-field cron, e.g. '0 9 * * 1-5'"),
    prompt: str = typer.Option(..., "--prompt"),
    timezone: str = typer.Option("UTC", "--timezone"),
    budget: float = typer.Option(None, "--budget", help="Optional tree cap for runs created by this schedule."),
) -> None:
    """Create a cron schedule."""
    payload = {"name": name, "agent": agent, "cron": cron, "timezone": timezone, "prompt": prompt, "budget_usd": budget}
    data = _call(ctx, "POST", "/api/v1/schedules", json=payload)
    if ctx.obj.json_out:
        _emit_json(data)
        return
    console.print(f"[green]Scheduled[/green] [bold]{data['name']}[/bold] ({data['id']}) → next run {data['next_run_at']} ({data['timezone']}).")


@schedule_app.command("pause")
def schedule_pause(ctx: typer.Context, schedule_id: str = typer.Argument(...)) -> None:
    """Pause a schedule."""
    data = _call(ctx, "PATCH", f"/api/v1/schedules/{schedule_id}", json={"enabled": False})
    _emit_json(data) if ctx.obj.json_out else console.print(f"Paused schedule {data['id']}.")


@schedule_app.command("resume")
def schedule_resume(ctx: typer.Context, schedule_id: str = typer.Argument(...)) -> None:
    """Resume a paused schedule (next run is recomputed from now)."""
    data = _call(ctx, "PATCH", f"/api/v1/schedules/{schedule_id}", json={"enabled": True})
    _emit_json(data) if ctx.obj.json_out else console.print(f"Resumed schedule {data['id']} → next run {data['next_run_at']}.")


@schedule_app.command("run")
def schedule_run(ctx: typer.Context, schedule_id: str = typer.Argument(...)) -> None:
    """Fire a schedule now (manual occurrence; does not move next_run_at)."""
    data = _call(ctx, "POST", f"/api/v1/schedules/{schedule_id}/run")
    _emit_json(data) if ctx.obj.json_out else console.print(f"Queued message {data['message_id']} for schedule {schedule_id}.")


@schedule_app.command("rm")
def schedule_rm(ctx: typer.Context, schedule_id: str = typer.Argument(...)) -> None:
    """Delete a schedule."""
    data = _call(ctx, "DELETE", f"/api/v1/schedules/{schedule_id}")
    _emit_json(data) if ctx.obj.json_out else console.print(f"Deleted schedule {data['removed']}.")


@trigger_app.command("ls")
def trigger_ls(ctx: typer.Context) -> None:
    """List triggers."""
    data = _call(ctx, "GET", "/api/v1/triggers")
    if ctx.obj.json_out:
        _emit_json(data)
        return
    table = Table(title="Triggers")
    table.add_column("id", style="dim")
    table.add_column("name", style="bold")
    table.add_column("kind")
    table.add_column("agent")
    table.add_column("enabled")
    table.add_column("fires", justify="right")
    table.add_column("last fired", style="dim")
    for t in data["triggers"]:
        table.add_row(t["id"], t["name"], t["kind"], t["agent_name"], "yes" if t["enabled"] else "no", str(t["fire_count"]), t["last_fired_at"] or "—")
    console.print(table)


@trigger_app.command("new")
def trigger_new(
    ctx: typer.Context,
    name: str = typer.Argument(...),
    agent: str = typer.Option(..., "--agent"),
    kind: str = typer.Option("webhook", "--kind", help="webhook | github_pull_request | github_workflow_run"),
    prompt_template: str = typer.Option(..., "--prompt-template", help="Placeholders like {number}, {title}, {repo}, {payload}"),
    config: str = typer.Option("{}", "--config", help="JSON config object (repo, conditions, interval_s, base_branch, label, workflow, conclusions, ...)"),
    one_shot: bool = typer.Option(False, "--one-shot"),
) -> None:
    """Create a trigger. Webhook triggers return a signing secret and hook path."""
    try:
        cfg = json.loads(config)
    except ValueError as exc:
        console.print(f"[red]--config must be valid JSON:[/red] {exc}")
        raise typer.Exit(1) from None
    data = _call(ctx, "POST", "/api/v1/triggers", json={"name": name, "agent": agent, "kind": kind, "config": cfg, "prompt_template": prompt_template, "one_shot": one_shot})
    if ctx.obj.json_out:
        _emit_json(data)
        return
    console.print(f"[green]Created trigger[/green] [bold]{data['name']}[/bold] ({data['id']}, {data['kind']}).")
    if data["kind"] == "webhook":
        console.print(f"Hook path: {data['webhook_path']}")
        console.print(f"Signing secret: [yellow]{data['secret']}[/yellow]")
        console.print("Signature header: X-Guildhouse-Signature: sha256=<hex hmac_sha256(secret, raw_body)>")


@trigger_app.command("show")
def trigger_show(ctx: typer.Context, trigger_id: str = typer.Argument(...)) -> None:
    """Show a trigger, including its signing secret and poll state."""
    data = _call(ctx, "GET", f"/api/v1/triggers/{trigger_id}")
    if ctx.obj.json_out:
        _emit_json(data)
        return
    console.print(Panel(
        "\n".join([
            f"[bold]{data['name']}[/bold] ({data['id']}) · {data['kind']} · agent [bold]{data['agent_name']}[/bold]",
            f"enabled: {data['enabled']} · one_shot: {data['one_shot']} · fires: {data['fire_count']} · last fired: {data['last_fired_at'] or '—'}",
            f"config: {json.dumps(data['config'], ensure_ascii=False)}",
            f"prompt template: {data['prompt_template']}",
            (f"hook path: {data['webhook_path']}\nsigning secret: {data['secret']}" if data["kind"] == "webhook" else ""),
            (f"state: {json.dumps(data['state'], ensure_ascii=False)[:500]}" if data.get("state") else ""),
        ]).strip(),
        title="trigger",
        border_style="cyan",
    ))


@trigger_app.command("enable")
def trigger_enable(ctx: typer.Context, trigger_id: str = typer.Argument(...)) -> None:
    """Enable a trigger."""
    data = _call(ctx, "PATCH", f"/api/v1/triggers/{trigger_id}", json={"enabled": True})
    _emit_json(data) if ctx.obj.json_out else console.print(f"Enabled trigger {data['id']}.")


@trigger_app.command("disable")
def trigger_disable(ctx: typer.Context, trigger_id: str = typer.Argument(...)) -> None:
    """Disable a trigger."""
    data = _call(ctx, "PATCH", f"/api/v1/triggers/{trigger_id}", json={"enabled": False})
    _emit_json(data) if ctx.obj.json_out else console.print(f"Disabled trigger {data['id']}.")


@trigger_app.command("rm")
def trigger_rm(ctx: typer.Context, trigger_id: str = typer.Argument(...)) -> None:
    """Delete a trigger."""
    data = _call(ctx, "DELETE", f"/api/v1/triggers/{trigger_id}")
    _emit_json(data) if ctx.obj.json_out else console.print(f"Deleted trigger {data['removed']}.")


# ----------------------------------------------------------- gateway keys
@gateway_app.command("keys")
def gateway_keys_ls(ctx: typer.Context) -> None:
    """List scoped gateway keys (metadata only; secrets are never shown again)."""
    data = _call(ctx, "GET", "/api/v1/gateway/keys")
    if ctx.obj.json_out:
        _emit_json(data)
        return
    table = Table(title="Gateway keys")
    table.add_column("id", style="dim")
    table.add_column("name", style="bold")
    table.add_column("prefix", style="dim")
    table.add_column("allowed agents")
    table.add_column("max budget", justify="right")
    table.add_column("max wait", justify="right")
    table.add_column("rate/min", justify="right")
    table.add_column("calls", justify="right")
    table.add_column("spend / limit", justify="right")
    table.add_column("status")
    table.add_column("last used", style="dim")
    keys = data["keys"]
    if not keys:
        table.add_row("—", "(none)", "—", "—", "—", "—", "—", "—", "—", "—", "—")
    for k in keys:
        table.add_row(
            k["id"],
            k["name"],
            k["key_prefix"] + "…",
            ", ".join(k["allowed_agents"]) or "all",
            f"${k['max_budget_usd']:.2f}" if k["max_budget_usd"] is not None else "—",
            f"{k['max_wait_s']:.0f}s" if k["max_wait_s"] is not None else "—",
            str(k["rate_limit_rpm"]) if k.get("rate_limit_rpm") is not None else "—",
            str(k.get("calls_total", 0)),
            (f"${k.get('spend_usd', 0.0):.4f}" + (f" / ${k['max_spend_usd']:.2f}" if k.get("max_spend_usd") is not None else ""))
            if (k.get("spend_usd") or k.get("max_spend_usd") is not None)
            else "—",
            "enabled" if k["enabled"] else "paused",
            k["last_used_at"] or "never",
        )
    console.print(table)


@gateway_app.command("threads")
def gateway_threads_ls(
    ctx: typer.Context,
    agent: str = typer.Option(None, "--agent", help="Filter by agent name or id."),
    limit: int = typer.Option(50, "--limit", min=1, max=200),
) -> None:
    """List stored gateway thread memories (metadata only — never the transcript)."""
    params: dict[str, Any] = {"limit": limit}
    if agent:
        params["agent"] = agent
    data = _call(ctx, "GET", "/api/v1/gateway/threads", params=params)
    if ctx.obj.json_out:
        _emit_json(data)
        return
    table = Table(title="Gateway thread memory")
    table.add_column("id", style="dim")
    table.add_column("agent", style="bold")
    table.add_column("thread key")
    table.add_column("turns", justify="right")
    table.add_column("chars", justify="right")
    table.add_column("pending", justify="right")
    table.add_column("updated", style="dim")
    threads = data["threads"]
    if not threads:
        table.add_row("—", "—", "(none)", "—", "—", "—", "—")
    for t in threads:
        table.add_row(t["id"], t["agent"], t["thread_key"], str(t["turn_count"]), str(t["chars"]), str(t["pending"]), t["updated_at"])
    console.print(table)


@gateway_app.command("thread-rm")
def gateway_thread_rm(ctx: typer.Context, thread_id: str = typer.Argument(...)) -> None:
    """Forget one gateway thread memory (the next call with that thread id starts fresh)."""
    data = _call(ctx, "DELETE", f"/api/v1/gateway/threads/{thread_id}")
    _emit_json(data) if ctx.obj.json_out else console.print(f"Forgot thread memory {data['removed']} ({data['agent']} · {data['thread_key']}).")


@gateway_app.command("calls")
def gateway_calls_ls(
    ctx: typer.Context,
    key: str = typer.Option(None, "--key", help="Filter by key name or id."),
    limit: int = typer.Option(30, "--limit", min=1, max=200),
) -> None:
    """List recent gateway model calls (key, caller, agent, run status, tree cost)."""
    params: dict[str, Any] = {"limit": limit}
    if key:
        params["key"] = key
    data = _call(ctx, "GET", "/api/v1/gateway/calls", params=params)
    if ctx.obj.json_out:
        _emit_json(data)
        return
    table = Table(title="Gateway calls")
    table.add_column("time", style="dim")
    table.add_column("key")
    table.add_column("caller")
    table.add_column("agent", style="bold")
    table.add_column("status")
    table.add_column("cost", justify="right")
    table.add_column("run", style="dim")
    calls = data["calls"]
    if not calls:
        table.add_row("—", "—", "—", "—", "—", "—", "—")
    for c in calls:
        table.add_row(
            c["created_at"][:19].replace("T", " "),
            c["key_name"] or "owner",
            c["caller"],
            c["agent"],
            c["run_status"] or "—",
            f"${c['cost_usd']:.4f}",
            c["run_id"],
        )
    console.print(table)


@gateway_app.command("new")
def gateway_key_new(
    ctx: typer.Context,
    name: str = typer.Argument(..., help="Key name (2-40 chars, lowercase letters, digits, - or _)."),
    agent: list[str] | None = typer.Option(None, "--agent", help="Allowed agent (repeatable; omit to allow all agents)."),  # noqa: B008
    max_budget: float = typer.Option(None, "--max-budget", help="Per-call budget ceiling in USD."),
    max_spend: float = typer.Option(None, "--max-spend", help="Cumulative spend ceiling across all calls in USD."),
    max_wait: float = typer.Option(None, "--max-wait", help="Wait ceiling in seconds (max 600)."),
    rate_limit: int = typer.Option(None, "--rate-limit", help="Requests per minute ceiling (1-600)."),
) -> None:
    """Create a scoped gateway key. The secret is printed once."""
    payload: dict[str, Any] = {"name": name}
    if agent:
        payload["allowed_agents"] = list(agent)
    if max_budget is not None:
        payload["max_budget_usd"] = max_budget
    if max_spend is not None:
        payload["max_spend_usd"] = max_spend
    if max_wait is not None:
        payload["max_wait_s"] = max_wait
    if rate_limit is not None:
        payload["rate_limit_rpm"] = rate_limit
    data = _call(ctx, "POST", "/api/v1/gateway/keys", json=payload)
    if ctx.obj.json_out:
        _emit_json(data)
        return
    console.print(
        Panel(
            "\n".join(
                [
                    f"id:      {data['id']}",
                    f"name:    {data['name']}",
                    f"agents:  {', '.join(data['allowed_agents']) or 'all'}",
                    f"limits:  budget={('$' + format(data['max_budget_usd'], '.2f')) if data['max_budget_usd'] is not None else 'charter cap'} · spend={('$' + format(data['max_spend_usd'], '.2f')) if data.get('max_spend_usd') is not None else 'unlimited'} · wait={format(data['max_wait_s'], '.0f') + 's' if data['max_wait_s'] is not None else 'default'} · rate={format(data['rate_limit_rpm'], '.0f') + '/min' if data.get('rate_limit_rpm') is not None else 'unlimited'}",
                    "",
                    f"key:     {data['key']}",
                    "",
                    "Copy it now — only a hash is stored and it will not be shown again.",
                    "Use it as x-api-key or Authorization: Bearer on POST /v1/messages and /v1/chat/completions.",
                ]
            ),
            title="gateway key created",
            border_style="cyan",
        )
    )


@gateway_app.command("set")
def gateway_key_set(
    ctx: typer.Context,
    key_id: str = typer.Argument(...),
    agent: list[str] | None = typer.Option(None, "--agent", help="Replace allowed agents (repeatable)."),  # noqa: B008
    all_agents: bool = typer.Option(False, "--all-agents", help="Clear the agent allowlist (allow every agent)."),
    max_budget: float = typer.Option(None, "--max-budget", help="Per-call cap in USD (0 clears)."),
    max_spend: float = typer.Option(None, "--max-spend", help="Lifetime spend cap in USD (0 clears)."),
    max_wait: float = typer.Option(None, "--max-wait", help="Wait ceiling in seconds (0 clears)."),
    rate_limit: int = typer.Option(None, "--rate-limit", help="Requests per minute 1-600 (0 clears)."),
) -> None:
    """Update a gateway key's allowlist or limits (pass 0 to clear a numeric limit)."""
    if agent and all_agents:
        console.print("[red]Use either --agent or --all-agents, not both.[/red]")
        raise typer.Exit(1)
    payload: dict[str, Any] = {}
    if all_agents:
        payload["allowed_agents"] = []
    elif agent:
        payload["allowed_agents"] = list(agent)
    for field, value in (("max_budget_usd", max_budget), ("max_spend_usd", max_spend), ("max_wait_s", max_wait), ("rate_limit_rpm", rate_limit)):
        if value is not None:
            if value < 0:
                console.print(f"[red]{field} must not be negative — use 0 to clear the limit.[/red]")
                raise typer.Exit(1)
            payload[field] = value if value > 0 else None
    if not payload:
        console.print("[red]Nothing to update.[/red] Pass --agent/--all-agents or a limit (use 0 to clear).")
        raise typer.Exit(1)
    data = _call(ctx, "PATCH", f"/api/v1/gateway/keys/{key_id}", json=payload)
    if ctx.obj.json_out:
        _emit_json(data)
        return
    console.print(f"Updated gateway key {data['id']} ({data['name']}).")


@gateway_app.command("pause")
def gateway_key_pause(ctx: typer.Context, key_id: str = typer.Argument(...)) -> None:
    """Pause a gateway key (requests with it are rejected until resumed)."""
    data = _call(ctx, "PATCH", f"/api/v1/gateway/keys/{key_id}", json={"enabled": False})
    _emit_json(data) if ctx.obj.json_out else console.print(f"Paused gateway key {data['id']} ({data['name']}).")


@gateway_app.command("resume")
def gateway_key_resume(ctx: typer.Context, key_id: str = typer.Argument(...)) -> None:
    """Resume a paused gateway key."""
    data = _call(ctx, "PATCH", f"/api/v1/gateway/keys/{key_id}", json={"enabled": True})
    _emit_json(data) if ctx.obj.json_out else console.print(f"Resumed gateway key {data['id']} ({data['name']}).")


@gateway_app.command("rm")
def gateway_key_rm(ctx: typer.Context, key_id: str = typer.Argument(...)) -> None:
    """Delete (revoke) a gateway key."""
    data = _call(ctx, "DELETE", f"/api/v1/gateway/keys/{key_id}")
    _emit_json(data) if ctx.obj.json_out else console.print(f"Deleted gateway key {data['removed']} ({data['name']}).")


def main() -> None:
    try:
        app()
    except KeyboardInterrupt:  # pragma: no cover
        sys.exit(130)


if __name__ == "__main__":  # pragma: no cover
    main()

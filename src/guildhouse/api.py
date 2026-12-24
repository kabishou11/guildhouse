from __future__ import annotations

import asyncio
import json
import math
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any
from urllib.parse import quote

from fastapi import Body, Depends, FastAPI, HTTPException, Query, Request
from fastapi.responses import FileResponse, JSONResponse, PlainTextResponse, Response, StreamingResponse

from . import __version__
from . import gateway as gateway_mod
from .automations import MAX_WEBHOOK_BODY, WebhookAuthError
from .channels import MAX_CHANNEL_EVENT_BODY
from .config import ConfigError, is_loopback_host
from .events import format_event
from .gateway import GatewayError, OpenAIError
from .gateway_keys import KeyRateLimiter
from .security import SECURITY_HEADERS, LoginLimiter, origin_allowed, token_matches
from .service import BadRequest, Conflict, NotFound, ServiceError
from .state import AppState

STATE_CHANGING = {"POST", "PUT", "PATCH", "DELETE"}


class _BodyTooLarge(Exception):
    def __init__(self, limit: int):
        super().__init__(str(limit))
        self.limit = limit


async def _read_bounded(request: Request, limit: int) -> bytes:
    """Read a request body without ever buffering more than ``limit`` bytes."""
    declared = request.headers.get("content-length")
    if declared and declared.isdigit() and int(declared) > limit:
        raise _BodyTooLarge(limit)
    chunks: list[bytes] = []
    total = 0
    async for chunk in request.stream():
        total += len(chunk)
        if total > limit:
            raise _BodyTooLarge(limit)
        chunks.append(chunk)
    return b"".join(chunks)


def _static_dir() -> Path:
    return Path(__file__).resolve().parent / "static"


def create_app(state: AppState, *, manage_lifespan: bool = True) -> FastAPI:
    limiter = LoginLimiter()
    key_limiter = KeyRateLimiter()

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        if manage_lifespan:
            await state.start()
        try:
            yield
        finally:
            if manage_lifespan:
                await state.stop()

    app = FastAPI(title="Guildhouse", version=__version__, lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
    app.state.guildhouse = state

    @app.middleware("http")
    async def security_middleware(request: Request, call_next):
        if request.method in STATE_CHANGING:
            if not origin_allowed(request.headers.get("origin"), request.headers.get("host")):
                return JSONResponse(
                    {"error": {"code": "cross_origin_rejected", "message": "cross-origin state-changing requests are not allowed"}},
                    status_code=403,
                )
        response = await call_next(request)
        for key, value in SECURITY_HEADERS.items():
            response.headers.setdefault(key, value)
        if request.url.path.startswith("/api/") or request.url.path.startswith("/v1/"):
            response.headers.setdefault("Cache-Control", "no-store")
        return response

    @app.exception_handler(ServiceError)
    async def service_error_handler(_request: Request, exc: ServiceError):
        if isinstance(exc, NotFound):
            code, status = "not_found", 404
        elif isinstance(exc, Conflict):
            code, status = "conflict", 409
        elif isinstance(exc, BadRequest):
            code, status = "bad_request", 400
        else:
            code, status = "error", 400
        return JSONResponse({"error": {"code": code, "message": str(exc)}}, status_code=status)

    @app.exception_handler(GatewayError)
    async def gateway_error_handler(_request: Request, exc: GatewayError):
        headers = dict(exc.headers)
        return JSONResponse(exc.payload(), status_code=exc.status_code, headers=headers)

    @app.exception_handler(OpenAIError)
    async def openai_error_handler(_request: Request, exc: OpenAIError):
        return JSONResponse(exc.payload(), status_code=exc.status_code, headers=dict(exc.headers))

    def require_auth(request: Request) -> None:
        client = request.client.host if request.client else "local"
        if limiter.blocked(client):
            raise HTTPException(status_code=429, detail="too many failed authentication attempts; wait a minute")
        header = request.headers.get("authorization", "")
        provided = header[7:].strip() if header.lower().startswith("bearer ") else None
        if not token_matches(state.config.token, provided):
            limiter.fail(client)
            raise HTTPException(status_code=401, detail="authentication required", headers={"WWW-Authenticate": "Bearer"})
        limiter.reset(client)

    auth = Depends(require_auth)

    def gateway_api_key(request: Request) -> str | None:
        header = request.headers.get("authorization", "")
        if header.lower().startswith("bearer "):
            value = header[7:].strip()
            if value:
                return value
        key = request.headers.get("x-api-key")
        return key.strip() if key else None

    def require_gateway_auth(request: Request, *, openai: bool = False) -> gateway_mod.GatewayPrincipal:
        """The model-shaped ingress accepts the owner token or a scoped gateway key (Bearer or x-api-key)."""
        error_cls = OpenAIError if openai else GatewayError
        client = request.client.host if request.client else "local"
        if limiter.blocked(client):
            raise error_cls(429, "rate_limit_error", "too many failed authentication attempts; wait a minute")
        provided = gateway_api_key(request)
        if token_matches(state.config.token, provided):
            limiter.reset(client)
            return gateway_mod.GatewayPrincipal(is_owner=True)
        key_row = state.gateway_keys.authenticate(provided)
        if key_row is not None:
            limiter.reset(client)
            return gateway_mod.GatewayPrincipal(
                caller=key_row["name"],
                key_id=key_row["id"],
                allowed_agents=list(key_row["allowed_agents"] or []) or None,
                max_budget_usd=key_row["max_budget_usd"],
                max_spend_usd=key_row["max_spend_usd"],
                max_wait_s=key_row["max_wait_s"],
                rate_limit_rpm=key_row["rate_limit_rpm"],
                is_owner=False,
            )
        limiter.fail(client)
        raise error_cls(
            401,
            "authentication_error",
            "invalid or missing API key; use Authorization: Bearer <owner token or gateway key> or x-api-key: <owner token or gateway key>",
            headers={"WWW-Authenticate": "Bearer"},
        )

    def enforce_key_rate(principal: gateway_mod.GatewayPrincipal, *, openai: bool = False) -> None:
        if principal.is_owner or not principal.key_id or not principal.rate_limit_rpm:
            return
        if not key_limiter.allow(principal.key_id, principal.rate_limit_rpm):
            # Report when the oldest hit leaves the window, not a blanket 60 s.
            remaining = max(1, math.ceil(key_limiter.retry_after(principal.key_id)))
            error_cls = OpenAIError if openai else GatewayError
            raise error_cls(
                429,
                "rate_limit_error",
                f"gateway key {principal.caller!r} exceeded its rate limit ({principal.rate_limit_rpm} requests/minute)",
                headers={"Retry-After": str(min(60, remaining))},
            )

    # ------------------------------------------------------------- public
    @app.get("/api/v1/health")
    async def health():
        return {"status": "ok", "name": "guildhouse", "version": __version__}

    @app.post("/api/v1/hooks/{trigger_id}")
    async def webhook_trigger(trigger_id: str, request: Request):
        """Public webhook ingress authenticated by HMAC-SHA256, not the owner token."""
        try:
            raw = await _read_bounded(request, MAX_WEBHOOK_BODY)
        except _BodyTooLarge:
            return JSONResponse({"error": {"code": "payload_too_large", "message": f"webhook body exceeds {MAX_WEBHOOK_BODY} bytes"}}, status_code=413)
        try:
            out = state.automations.handle_webhook(
                trigger_id,
                raw,
                request.headers.get("x-guildhouse-signature"),
                request.headers.get("x-guildhouse-delivery"),
            )
        except WebhookAuthError as exc:
            return JSONResponse({"error": {"code": "unauthorized", "message": str(exc)}}, status_code=401)
        if out.get("fired"):
            state.runtime.wake()
        return JSONResponse(out, status_code=202)


    @app.post("/api/v1/channels/{channel_id}/events")
    async def channel_events(channel_id: str, request: Request):
        """Provider ingress (Slack/Feishu/webhook channel). Authenticated by the provider adapter, not the owner token."""
        try:
            raw = await _read_bounded(request, MAX_CHANNEL_EVENT_BODY)
        except _BodyTooLarge:
            return JSONResponse({"error": {"code": "payload_too_large", "message": f"channel event exceeds {MAX_CHANNEL_EVENT_BODY} bytes"}}, status_code=413)
        status_code, body = await state.channels.handle_provider_event(channel_id, request.headers, raw)
        if body.get("status") == "queued":
            state.runtime.wake()
        return JSONResponse(body, status_code=status_code)

    @app.get("/api/v1/me", dependencies=[auth])
    async def me():
        return {"ok": True, "role": "owner", "version": __version__}

    @app.get("/api/v1/config", dependencies=[auth])
    async def get_config():
        cfg = state.config
        return {
            "version": __version__,
            "workspace": str(cfg.workspace),
            "data_dir": str(cfg.data_dir),
            "host": cfg.host,
            "port": cfg.port,
            "providers": cfg.describe_providers(),
            "max_concurrent_runs": cfg.max_concurrent_runs,
        }

    @app.get("/api/v1/overview", dependencies=[auth])
    async def overview():
        return {
            "totals": state.service.stats(),
            "recent_runs": state.service.list_runs(limit=12),
            "pending_approvals": state.service.list_approvals(status="pending", limit=20),
            "org": state.service.org_graph(),
        }

    # ------------------------------------------------------------- agents
    @app.get("/api/v1/agents", dependencies=[auth])
    async def list_agents():
        return {"agents": state.service.list_agents()}

    @app.post("/api/v1/agents", dependencies=[auth], status_code=201)
    async def create_agent(payload: dict[str, Any] = Body(...)):
        return state.service.create_agent(payload)

    @app.get("/api/v1/agents/{ref}", dependencies=[auth])
    async def get_agent(ref: str):
        return state.service.get_agent(ref)

    @app.patch("/api/v1/agents/{ref}", dependencies=[auth])
    async def update_agent(ref: str, payload: dict[str, Any] = Body(...)):
        return state.service.update_agent(ref, payload)

    @app.post("/api/v1/agents/{ref}/charters", dependencies=[auth], status_code=201)
    async def create_charter(ref: str, payload: dict[str, Any] = Body(...)):
        return state.service.create_charter(ref, payload)

    @app.post("/api/v1/agents/{ref}/assign", dependencies=[auth], status_code=201)
    async def assign(ref: str, payload: dict[str, Any] = Body(...)):
        goal = payload.get("goal")
        if not isinstance(goal, str):
            raise BadRequest("goal must be a string")
        budget = payload.get("budget_usd")
        if budget is not None:
            try:
                budget = float(budget)
            except (TypeError, ValueError) as exc:
                raise BadRequest("budget_usd must be a number") from exc
        out = state.service.assign(ref, goal, budget_usd=budget)
        state.runtime.wake()
        return out

    # ------------------------------------------------------------ messages
    @app.post("/api/v1/messages", dependencies=[auth], status_code=201)
    async def send_message(payload: dict[str, Any] = Body(...)):
        to = payload.get("to")
        body = payload.get("body")
        subject = payload.get("subject", "")
        reply_to = payload.get("reply_to")
        if not isinstance(to, str) or not to.strip():
            raise BadRequest("'to' must be a non-empty agent name or id")
        if not isinstance(body, str) or not body.strip():
            raise BadRequest("'body' must be a non-empty string")
        if subject is None:
            subject = ""
        if not isinstance(subject, str):
            raise BadRequest("'subject' must be a string")
        if reply_to is not None and not isinstance(reply_to, str):
            raise BadRequest("'reply_to' must be a string or null")
        out = state.service.send_message_to_agent(to.strip(), body, sender_kind="human", subject=subject, reply_to=reply_to)
        state.runtime.wake()
        return out

    # ---------------------------------------------------------------- runs
    @app.get("/api/v1/runs", dependencies=[auth])
    async def list_runs(limit: int = Query(50, ge=1, le=200), agent_id: str | None = None, status: str | None = None, session_id: str | None = None):
        return {"runs": state.service.list_runs(limit=limit, agent_id=agent_id, status=status, session_id=session_id)}

    @app.get("/api/v1/runs/{run_id}", dependencies=[auth])
    async def get_run(run_id: str):
        return state.service.get_run(run_id)

    @app.post("/api/v1/runs/{run_id}/cancel", dependencies=[auth])
    async def cancel_run(run_id: str):
        out = state.service.cancel_run(run_id, reason="owner cancelled", actor="owner")
        state.runtime.cancel_tasks(out["cancelled_ids"])
        state.runtime.wake()
        return out

    @app.get("/api/v1/sessions/{session_id}/stream")
    async def session_stream(session_id: str, request: Request, after_seq: int = Query(0, ge=0)):
        require_auth(request)
        exists = state.db.fetchone("SELECT 1 AS x FROM sessions WHERE id = ?", (session_id,))
        if not exists:
            raise NotFound(f"session {session_id!r} not found")
        last_header = request.headers.get("last-event-id")
        cursor = after_seq
        if cursor == 0 and last_header and last_header.isdigit():
            cursor = int(last_header)

        async def gen():
            nonlocal cursor
            idle = 0.0
            yield "retry: 1000\n\n"
            while True:
                if await request.is_disconnected():
                    break
                rows = await asyncio.to_thread(
                    state.db.fetchall,
                    "SELECT * FROM events WHERE session_id = ? AND session_seq > ? ORDER BY session_seq ASC LIMIT 200",
                    (session_id, cursor),
                )
                if rows:
                    idle = 0.0
                    for row in rows:
                        ev = format_event(row)
                        cursor = ev["session_seq"]
                        data = json.dumps(ev, ensure_ascii=False)
                        yield f"id: {ev['session_seq']}\nevent: {ev['type']}\ndata: {data}\n\n"
                    continue
                if idle >= 15.0:
                    idle = 0.0
                    yield ": ping\n\n"
                await asyncio.sleep(0.25)
                idle += 0.25

        return StreamingResponse(
            gen(),
            media_type="text/event-stream",
            headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
        )

    # ----------------------------------------------------------- approvals
    @app.get("/api/v1/approvals", dependencies=[auth])
    async def list_approvals(status: str = "pending", limit: int = Query(100, ge=1, le=300)):
        return {"approvals": state.service.list_approvals(status=status, limit=limit)}

    @app.post("/api/v1/approvals/{approval_id}/decision", dependencies=[auth])
    async def decide_approval(approval_id: str, payload: dict[str, Any] = Body(...)):
        decision = payload.get("decision")
        reason = payload.get("reason")
        if not isinstance(decision, str):
            raise BadRequest("'decision' must be 'approve' or 'deny'")
        if reason is None:
            reason = ""
        if not isinstance(reason, str):
            raise BadRequest("'reason' must be a string")
        out = state.service.decide_approval(approval_id, decision, reason=reason, decided_by="owner")
        state.runtime.wake()
        return out

    # ------------------------------------------------------------ artifacts
    @app.get("/api/v1/artifacts/{artifact_id}", dependencies=[auth])
    async def get_artifact(artifact_id: str):
        return state.service.get_artifact(artifact_id)

    @app.get("/api/v1/artifacts/{artifact_id}/raw", dependencies=[auth])
    async def get_artifact_raw(artifact_id: str):
        data, meta = state.service.get_artifact_raw(artifact_id)
        filename = quote(meta["name"], safe="")
        return Response(
            content=data,
            media_type=meta["mime"],
            headers={"Content-Disposition": f"attachment; filename*=UTF-8''{filename}", "X-Content-Type-Options": "nosniff"},
        )

    # --------------------------------------------------------------- search
    @app.get("/api/v1/search", dependencies=[auth])
    async def search(q: str = Query("", max_length=200), agent_id: str | None = None, kind: str | None = None, limit: int = Query(20, ge=1, le=50)):
        return {"query": q, "results": state.service.search(q, agent_id=agent_id, kind=kind, limit=limit)}

    # ---------------------------------------------------------------- usage
    @app.get("/api/v1/usage", dependencies=[auth])
    async def usage(group_by: str = "agent"):
        return state.service.usage_summary(group_by)

    # ---------------------------------------------------------------- audit
    @app.get("/api/v1/audit", dependencies=[auth])
    async def audit(limit: int = Query(100, ge=1, le=500)):
        return {"entries": state.service.audit_list(limit=limit), "chain": state.service.audit_verify()}

    @app.get("/api/v1/audit/verify", dependencies=[auth])
    async def audit_verify():
        return state.service.audit_verify()

    @app.get("/api/v1/audit/export", dependencies=[auth])
    async def audit_export():
        return PlainTextResponse(
            state.service.audit_export(),
            media_type="application/x-ndjson",
            headers={"Content-Disposition": 'attachment; filename="guildhouse-audit.ndjson"'},
        )

    # ------------------------------------------------------------------ org
    @app.get("/api/v1/org", dependencies=[auth])
    async def org():
        return state.service.org_graph()

    # -------------------------------------------------------------- channels
    @app.get("/api/v1/channels", dependencies=[auth])
    async def list_channels():
        return {"channels": state.channels.list_channels()}

    @app.post("/api/v1/channels", dependencies=[auth], status_code=201)
    async def create_channel(payload: dict[str, Any] = Body(...)):
        return state.channels.create_channel(payload)

    @app.get("/api/v1/channels/{channel_id}", dependencies=[auth])
    async def get_channel(channel_id: str):
        return state.channels.get_channel(channel_id)

    @app.patch("/api/v1/channels/{channel_id}", dependencies=[auth])
    async def update_channel(channel_id: str, payload: dict[str, Any] = Body(...)):
        return state.channels.update_channel(channel_id, payload)

    @app.delete("/api/v1/channels/{channel_id}", dependencies=[auth])
    async def delete_channel(channel_id: str):
        return state.channels.delete_channel(channel_id)

    @app.get("/api/v1/channels/{channel_id}/addresses", dependencies=[auth])
    async def list_channel_addresses(channel_id: str):
        return {"addresses": state.channels.list_addresses(channel_id)}

    @app.post("/api/v1/channels/{channel_id}/addresses", dependencies=[auth], status_code=201)
    async def add_channel_address(channel_id: str, payload: dict[str, Any] = Body(...)):
        return state.channels.add_address(channel_id, payload.get("agent", ""), payload.get("external_id", ""), payload.get("display_name", ""))

    @app.delete("/api/v1/channels/{channel_id}/addresses/{agent_ref}", dependencies=[auth])
    async def remove_channel_address(channel_id: str, agent_ref: str):
        return state.channels.remove_address(channel_id, agent_ref)

    @app.get("/api/v1/channels/{channel_id}/candidates", dependencies=[auth])
    async def list_channel_candidates(channel_id: str):
        return {"candidates": state.channels.list_candidates(channel_id)}

    @app.post("/api/v1/channels/{channel_id}/simulate-inbound", dependencies=[auth])
    async def simulate_inbound(channel_id: str, payload: dict[str, Any] = Body(...)):
        out = state.channels.simulate_inbound(channel_id, payload)
        if out.get("status") == "queued":
            state.runtime.wake()
        return out

    @app.get("/api/v1/channels/{channel_id}/inbox", dependencies=[auth])
    async def channel_inbox(channel_id: str, limit: int = Query(50, ge=1, le=200)):
        return {"inbox": state.channels.list_inbox(channel_id, limit)}

    @app.get("/api/v1/channels/{channel_id}/outbox", dependencies=[auth])
    async def channel_outbox(channel_id: str, limit: int = Query(50, ge=1, le=200)):
        return {"outbox": state.channels.list_outbox(channel_id, limit)}

    @app.post("/api/v1/outbox/{outbox_id}/retry", dependencies=[auth])
    async def retry_outbox(outbox_id: str):
        out = state.channels.retry_outbox(outbox_id)
        state.runtime.wake()
        return out

    @app.get("/api/v1/memberships", dependencies=[auth])
    async def list_memberships(channel_id: str | None = None):
        return {"memberships": state.channels.list_memberships(channel_id)}

    @app.post("/api/v1/memberships", dependencies=[auth], status_code=201)
    async def create_membership(payload: dict[str, Any] = Body(...)):
        return state.channels.create_membership(payload)

    @app.get("/api/v1/memberships/{membership_id}", dependencies=[auth])
    async def get_membership(membership_id: str):
        return state.channels.get_membership(membership_id)

    @app.patch("/api/v1/memberships/{membership_id}", dependencies=[auth])
    async def update_membership(membership_id: str, payload: dict[str, Any] = Body(...)):
        return state.channels.update_membership(membership_id, payload)

    @app.delete("/api/v1/memberships/{membership_id}", dependencies=[auth])
    async def delete_membership(membership_id: str):
        return state.channels.delete_membership(membership_id)

    @app.post("/api/v1/memberships/{membership_id}/send", dependencies=[auth], status_code=201)
    async def proactive_membership_send(membership_id: str, payload: dict[str, Any] = Body(...)):
        out = state.channels.proactive_send(membership_id, payload.get("text", ""))
        state.runtime.wake()
        return out

    # ----------------------------------------------------------- automations
    @app.get("/api/v1/schedules", dependencies=[auth])
    async def list_schedules():
        return {"schedules": state.automations.list_schedules()}

    @app.post("/api/v1/schedules", dependencies=[auth], status_code=201)
    async def create_schedule(payload: dict[str, Any] = Body(...)):
        return state.automations.create_schedule(payload)

    @app.get("/api/v1/schedules/{schedule_id}", dependencies=[auth])
    async def get_schedule(schedule_id: str):
        return state.automations.get_schedule(schedule_id)

    @app.patch("/api/v1/schedules/{schedule_id}", dependencies=[auth])
    async def update_schedule(schedule_id: str, payload: dict[str, Any] = Body(...)):
        out = state.automations.update_schedule(schedule_id, payload)
        state.runtime.wake()
        return out

    @app.delete("/api/v1/schedules/{schedule_id}", dependencies=[auth])
    async def delete_schedule(schedule_id: str):
        return state.automations.delete_schedule(schedule_id)

    @app.post("/api/v1/schedules/{schedule_id}/run", dependencies=[auth])
    async def run_schedule_now(schedule_id: str):
        out = state.automations.run_schedule_now(schedule_id)
        state.runtime.wake()
        return out

    @app.get("/api/v1/triggers", dependencies=[auth])
    async def list_triggers():
        return {"triggers": state.automations.list_triggers()}

    @app.post("/api/v1/triggers", dependencies=[auth], status_code=201)
    async def create_trigger(payload: dict[str, Any] = Body(...)):
        return state.automations.create_trigger(payload)

    @app.get("/api/v1/triggers/{trigger_id}", dependencies=[auth])
    async def get_trigger(trigger_id: str):
        return state.automations.get_trigger(trigger_id)

    @app.patch("/api/v1/triggers/{trigger_id}", dependencies=[auth])
    async def update_trigger(trigger_id: str, payload: dict[str, Any] = Body(...)):
        out = state.automations.update_trigger(trigger_id, payload)
        state.runtime.wake()
        return out

    @app.delete("/api/v1/triggers/{trigger_id}", dependencies=[auth])
    async def delete_trigger(trigger_id: str):
        return state.automations.delete_trigger(trigger_id)

    # ------------------------------------------------------------------ team
    @app.get("/api/v1/team", dependencies=[auth])
    async def get_team():
        return {"org": state.service.org_graph(), "relations": state.org.relations(), "groups": state.org.groups()}

    @app.post("/api/v1/team/relations", dependencies=[auth], status_code=201)
    async def add_relation(payload: dict[str, Any] = Body(...)):
        out = state.org.add_relation(payload.get("parent", ""), payload.get("child", ""))
        return {**out, "relations": state.org.relations()}

    @app.delete("/api/v1/team/relations/{relation_id}", dependencies=[auth])
    async def remove_relation(relation_id: str):
        return state.org.remove_relation(relation_id)

    @app.post("/api/v1/team/groups", dependencies=[auth], status_code=201)
    async def create_group(payload: dict[str, Any] = Body(...)):
        return state.org.create_group(payload)

    @app.patch("/api/v1/team/groups/{group_id}", dependencies=[auth])
    async def update_group(group_id: str, payload: dict[str, Any] = Body(...)):
        return state.org.update_group(group_id, payload)

    @app.delete("/api/v1/team/groups/{group_id}", dependencies=[auth])
    async def delete_group(group_id: str):
        return state.org.delete_group(group_id)

    @app.post("/api/v1/team/groups/{group_id}/members", dependencies=[auth], status_code=201)
    async def add_group_member(group_id: str, payload: dict[str, Any] = Body(...)):
        agent = payload.get("agent")
        responsibility = payload.get("responsibility", "")
        if not isinstance(agent, str) or not isinstance(responsibility, str):
            raise BadRequest("agent and responsibility must be strings")
        return state.org.add_group_member(group_id, agent, responsibility)

    @app.delete("/api/v1/team/groups/{group_id}/members/{agent_ref}", dependencies=[auth])
    async def remove_group_member(group_id: str, agent_ref: str):
        return state.org.remove_group_member(group_id, agent_ref)

    # ---------------------------------------------------------------- topics
    @app.get("/api/v1/topics", dependencies=[auth])
    async def list_topics(status: str | None = None, limit: int = Query(100, ge=1, le=200)):
        return {"topics": state.topics.list(status=status, limit=limit)}

    @app.post("/api/v1/topics", dependencies=[auth], status_code=201)
    async def create_topic(payload: dict[str, Any] = Body(...)):
        return state.topics.create(payload)

    @app.get("/api/v1/topics/{topic_id}", dependencies=[auth])
    async def get_topic(topic_id: str):
        return state.topics.get(topic_id)

    @app.patch("/api/v1/topics/{topic_id}", dependencies=[auth])
    async def update_topic(topic_id: str, payload: dict[str, Any] = Body(...)):
        return state.topics.update_meta(topic_id, payload)

    @app.post("/api/v1/topics/{topic_id}/brief", dependencies=[auth])
    async def update_topic_brief(topic_id: str, payload: dict[str, Any] = Body(...)):
        data = dict(payload)
        if_version = data.pop("if_version", None)
        if if_version is not None and (isinstance(if_version, bool) or not isinstance(if_version, int)):
            raise BadRequest("if_version must be an integer")
        return state.topics.update_brief(topic_id, data, if_version=if_version)

    @app.post("/api/v1/topics/{topic_id}/waiting", dependencies=[auth])
    async def set_topic_waiting(topic_id: str, payload: dict[str, Any] = Body(...)):
        return state.topics.set_waiting(topic_id, payload.get("waiting_on", ""))

    @app.post("/api/v1/topics/{topic_id}/result", dependencies=[auth])
    async def topic_result_ready(topic_id: str, payload: dict[str, Any] = Body(default={})):
        note = payload.get("note", "") if isinstance(payload, dict) else ""
        return state.topics.mark_result_ready(topic_id, note or "")

    @app.post("/api/v1/topics/{topic_id}/archive", dependencies=[auth])
    async def archive_topic(topic_id: str):
        return state.topics.set_status(topic_id, "archive")

    @app.post("/api/v1/topics/{topic_id}/reopen", dependencies=[auth])
    async def reopen_topic(topic_id: str):
        return state.topics.set_status(topic_id, "reopen")

    @app.post("/api/v1/topics/{topic_id}/participants", dependencies=[auth], status_code=201)
    async def add_topic_participant(topic_id: str, payload: dict[str, Any] = Body(...)):
        return state.topics.add_participant(topic_id, payload.get("agent", ""), payload.get("responsibility", ""))

    @app.delete("/api/v1/topics/{topic_id}/participants/{agent_ref}", dependencies=[auth])
    async def remove_topic_participant(topic_id: str, agent_ref: str):
        return state.topics.remove_participant(topic_id, agent_ref)

    @app.post("/api/v1/topics/{topic_id}/links", dependencies=[auth], status_code=201)
    async def add_topic_link(topic_id: str, payload: dict[str, Any] = Body(...)):
        return state.topics.add_link(topic_id, payload.get("kind", ""), payload.get("ref", ""), payload.get("label", ""))

    @app.delete("/api/v1/topics/{topic_id}/links/{link_id}", dependencies=[auth])
    async def remove_topic_link(topic_id: str, link_id: int):
        return state.topics.remove_link(topic_id, link_id)

    # -------------------------------------------------------------- gateway
    # Harness-independent persistent subagents as a model endpoint. The Anthropic
    # Messages shape lets any SDK/harness call `agent:<name>`; runs stay governed.
    @app.get("/api/v1/gateway/keys", dependencies=[auth])
    async def list_gateway_keys():
        return {"keys": state.gateway_keys.list_keys()}

    @app.post("/api/v1/gateway/keys", dependencies=[auth], status_code=201)
    async def create_gateway_key(payload: dict[str, Any] = Body(...)):
        return state.gateway_keys.create_key(payload)

    @app.patch("/api/v1/gateway/keys/{key_id}", dependencies=[auth])
    async def update_gateway_key(key_id: str, payload: dict[str, Any] = Body(...)):
        return state.gateway_keys.update_key(key_id, payload)

    @app.delete("/api/v1/gateway/keys/{key_id}", dependencies=[auth])
    async def delete_gateway_key(key_id: str):
        return state.gateway_keys.delete_key(key_id)

    @app.get("/api/v1/gateway/calls", dependencies=[auth])
    async def list_gateway_calls(key: str | None = None, limit: int = Query(50, ge=1, le=200)):
        return {"calls": state.gateway_keys.list_calls(key=key, limit=limit)}

    @app.get("/api/v1/gateway/threads", dependencies=[auth])
    async def list_gateway_threads(agent: str | None = None, limit: int = Query(100, ge=1, le=200)):
        return {"threads": gateway_mod.list_threads(state, agent=agent, limit=limit)}

    @app.delete("/api/v1/gateway/threads/{thread_id}", dependencies=[auth])
    async def delete_gateway_thread(thread_id: str):
        return gateway_mod.delete_thread(state, thread_id)

    @app.get("/v1/models")
    async def gateway_models(request: Request):
        principal = require_gateway_auth(request)
        return gateway_mod.models_payload(state, principal)

    @app.post("/v1/messages")
    async def gateway_messages(request: Request):
        principal = require_gateway_auth(request)
        raw = await request.body()
        if len(raw) > gateway_mod.MAX_GATEWAY_BODY:
            raise GatewayError(413, "request_too_large", f"request body exceeds {gateway_mod.MAX_GATEWAY_BODY} bytes")
        try:
            payload = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise GatewayError(400, "invalid_request_error", "request body must be valid JSON") from exc
        req = gateway_mod.parse_request(
            payload,
            thread_header=request.headers.get("x-guildhouse-thread"),
            caller_header=request.headers.get("x-guildhouse-caller"),
        )
        enforce_key_rate(principal)
        out = gateway_mod.submit(state, req, principal)
        wait_s = gateway_mod.wait_seconds(state, req, principal)
        base_headers = {
            "X-Guildhouse-Run-Id": out["run_id"],
            "X-Guildhouse-Session-Id": out["session_id"],
            "X-Guildhouse-Agent": req.agent_ref,
        }
        if req.thread_id and gateway_mod.header_safe(req.thread_id):
            base_headers["X-Guildhouse-Thread"] = req.thread_id
        if req.stream:
            stream = gateway_mod.stream_events(state, out, req, wait_s)
            return StreamingResponse(
                stream,
                media_type="text/event-stream",
                headers={**base_headers, "Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
            )
        snap, err = await gateway_mod.wait_for_run(state, out, wait_s)
        if err is not None:
            raise GatewayError(err.status_code, err.error_type, err.message, extra=err.extra, headers={**base_headers, **err.headers})
        return JSONResponse(gateway_mod.message_response(snap, req), headers=base_headers)

    @app.post("/v1/chat/completions")
    async def gateway_chat_completions(request: Request):
        """OpenAI Chat Completions-compatible ingress for the same persistent subagents."""
        principal = require_gateway_auth(request, openai=True)
        raw = await request.body()
        if len(raw) > gateway_mod.MAX_GATEWAY_BODY:
            raise OpenAIError(413, "request_too_large", f"request body exceeds {gateway_mod.MAX_GATEWAY_BODY} bytes")
        try:
            payload = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise OpenAIError(400, "invalid_request_error", "request body must be valid JSON") from exc
        try:
            req = gateway_mod.parse_openai_request(
                payload,
                thread_header=request.headers.get("x-guildhouse-thread"),
                caller_header=request.headers.get("x-guildhouse-caller"),
            )
            enforce_key_rate(principal, openai=True)
            out = gateway_mod.submit(state, req, principal)
        except GatewayError as exc:
            raise OpenAIError(exc.status_code, exc.error_type, exc.message, extra=exc.extra, headers=exc.headers) from exc
        wait_s = gateway_mod.wait_seconds(state, req, principal)
        base_headers = {
            "X-Guildhouse-Run-Id": out["run_id"],
            "X-Guildhouse-Session-Id": out["session_id"],
            "X-Guildhouse-Agent": req.agent_ref,
        }
        if req.thread_id and gateway_mod.header_safe(req.thread_id):
            base_headers["X-Guildhouse-Thread"] = req.thread_id
        if req.stream:
            stream = gateway_mod.stream_events(state, out, req, wait_s)
            return StreamingResponse(
                stream,
                media_type="text/event-stream",
                headers={**base_headers, "Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
            )
        snap, err = await gateway_mod.wait_for_run(state, out, wait_s)
        if err is not None:
            raise OpenAIError(err.status_code, err.error_type, err.message, extra=err.extra, headers={**base_headers, **err.headers})
        return JSONResponse(gateway_mod.openai_completion(snap, req), headers=base_headers)

    @app.post("/v1/messages/count_tokens")
    async def gateway_count_tokens(request: Request):
        """Anthropic count_tokens: conservative input estimate, no run created."""
        principal = require_gateway_auth(request)
        raw = await request.body()
        if len(raw) > gateway_mod.MAX_GATEWAY_BODY:
            raise GatewayError(413, "request_too_large", f"request body exceeds {gateway_mod.MAX_GATEWAY_BODY} bytes")
        try:
            payload = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise GatewayError(400, "invalid_request_error", "request body must be valid JSON") from exc
        try:
            req = gateway_mod.parse_request(
                payload,
                thread_header=request.headers.get("x-guildhouse-thread"),
                caller_header=request.headers.get("x-guildhouse-caller"),
            )
            _detail = gateway_mod.model_detail(state, req.model, principal)
            if _detail is None:
                raise GatewayError(404, "not_found_error", f"model {req.model!r} not found or not allowed for this key")
            return gateway_mod.count_tokens(state, req, payload)
        except GatewayError as exc:
            if exc.status_code in (400, 404):
                raise
            raise GatewayError(400, "invalid_request_error", exc.message, extra=exc.extra) from exc

    @app.get("/v1/models/{model_id}")
    async def gateway_model_detail(model_id: str, request: Request):
        """Single model detail (Anthropic + OpenAI shape)."""
        principal = require_gateway_auth(request)
        detail = gateway_mod.model_detail(state, model_id, principal)
        if detail is None:
            error_cls = OpenAIError if model_id.startswith("gpt") else GatewayError
            raise error_cls(404, "not_found_error", f"model {model_id!r} not found or not allowed for this key")
        return detail

    @app.get("/v1/gateway/runs/{run_id}")
    async def gateway_run(run_id: str, request: Request):
        principal = require_gateway_auth(request)
        snap = await asyncio.to_thread(gateway_mod.snapshot, state, run_id)
        if not principal.is_owner and principal.allowed_agents and snap["agent"] not in principal.allowed_agents:
            raise GatewayError(403, "permission_error", f"this gateway key is not allowed to read runs of agent {snap['agent']!r}")
        return snap

    @app.post("/v1/gateway/runs/{run_id}/cancel")
    async def gateway_run_cancel(run_id: str, request: Request, payload: dict[str, Any] = Body(default={})):
        """Cancel a gateway run. Scoped keys can cancel runs of their allowed agents."""
        principal = require_gateway_auth(request)
        reason = str(payload.get("reason") or "gateway caller cancelled")[:500] if isinstance(payload, dict) else "gateway caller cancelled"
        snap = await asyncio.to_thread(gateway_mod.snapshot, state, run_id)
        if not principal.is_owner and principal.allowed_agents and snap["agent"] not in principal.allowed_agents:
            raise GatewayError(403, "permission_error", f"this gateway key is not allowed to cancel runs of agent {snap['agent']!r}")
        actor = "owner" if principal.is_owner else f"gateway:{principal.caller}"
        out = state.service.cancel_run(run_id, reason=reason, actor=actor)
        state.runtime.cancel_tasks(out["cancelled_ids"])
        state.runtime.wake()
        return {**out, "run_status": "cancelled" if out["cancelled_ids"] else snap["status"]}

    # --------------------------------------------------------------- static
    static = _static_dir()

    @app.get("/{full_path:path}", include_in_schema=False)
    async def spa(full_path: str):
        if full_path.startswith("api/") or full_path.startswith("v1/"):
            return JSONResponse({"error": {"code": "not_found", "message": "unknown API route"}}, status_code=404)
        index = static / "index.html"
        if not index.exists():
            return JSONResponse(
                {
                    "name": "guildhouse",
                    "message": "WebUI assets are not built. Run `make web` (or `cd web && npm install && npm run build`).",
                    "api": "/api/v1/health",
                    "docs": "https://github.com/kabishou11/guildhouse",
                }
            )
        if full_path:
            candidate = (static / full_path).resolve()
            try:
                candidate.relative_to(static.resolve())
            except ValueError:
                raise HTTPException(status_code=404, detail="not found") from None
            if candidate.is_file():
                headers = {"Cache-Control": "public, max-age=31536000, immutable"} if full_path.startswith("assets/") else {}
                return FileResponse(candidate, headers=headers)
        return FileResponse(index, headers={"Cache-Control": "no-cache"})

    return app


def validate_bind(config_host: str, allow_remote: bool) -> None:
    if not is_loopback_host(config_host) and not allow_remote:
        raise ConfigError(
            "refusing to bind a non-loopback address without GUILDHOUSE_ALLOW_REMOTE=1; "
            "Guildhouse is local-first and its API token is the only access control"
        )

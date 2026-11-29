"""FastAPI entrypoint. `/api/chat` streams agent turns (chat and voice both use it, log D29); `/api/voice/token`
mints Live tokens; `/api/agent/*` is the passcode-checked human agent console (log D41)."""

import asyncio
import logging
import math
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from dataclasses import dataclass
from typing import Annotated, Any, Literal

from fastapi import Depends, FastAPI, Header, HTTPException, Path, Query, Request, Response
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, Field
from sse_starlette.sse import EventSourceResponse

from app.agent import console
from app.agent.deps import Deps
from app.agent.llm import GeminiLLM
from app.agent.orchestrator import run_turn
from app.agent.sessions import InMemorySessionStore
from app.desk.persistence import PgPersistence, ensure_loaded, save_workspace
from app.desk.roles import Role
from app.desk.seed import seed_inbox
from app.config import Settings, get_settings
from app.db import apply_schema, make_pool
from app.events import DoneEvent, ErrorEvent
from app.help import find_article, load_help
from app.rag.embeddings import GeminiEmbedder
from app.rag.retriever import PgVectorRetriever
from app.ratelimit import SlidingWindowLimiter
from app.tools.billing import load_billing
from app.tools.stores import DemoWorkspaces, InMemoryRefundLedger, InMemoryTicketStore
from app.voice import GeminiVoiceTokenIssuer, VoiceTokenError, VoiceTokenIssuer

logger = logging.getLogger("support_agent")


# Matches ID_PATTERN in frontend/lib/session.ts.
SessionId = Annotated[str, Field(min_length=8, max_length=64, pattern=r"^[A-Za-z0-9_-]+$")]


class ChatRequest(BaseModel):
    session_id: SessionId
    message: str = Field(min_length=1, max_length=2000)
    # Browser-held id for this visitor's copy of the demo data (review H1). Defaults to the session.
    workspace_id: SessionId | None = None


class VoiceTokenRequest(BaseModel):
    session_id: SessionId


AgentName = Annotated[str, Field(min_length=1, max_length=60, pattern=r"\S")]


class TakeoverRequest(BaseModel):
    agent_name: AgentName | None = None  # ignored: the acting person comes from the desk headers
    force: bool = False  # take the chat from the colleague who has it, announced to the customer (P18)


class HumanMessageRequest(BaseModel):
    agent_name: AgentName | None = None
    text: str = Field(min_length=1, max_length=2000)


class DecisionRequest(BaseModel):
    reviewer: AgentName | None = None  # ignored: decisions are recorded under the acting person
    decision: Literal["approve", "deny", "resolve"]
    amount_usd: float | None = Field(default=None, gt=0, le=100_000)
    # Shown to the customer in chat and in the email, so the human agent writes it for them.
    note: str = Field(min_length=1, max_length=1000)
    # For finance and the audit trail; never shown to the customer (log D46).
    internal_note: str = Field(default="", max_length=1000)
    # Lets someone who cannot decide refunds close a refund case, with a recorded reason (P23).
    close_reason: Literal["customer_withdrew", "duplicate_case"] | None = None


class AssignRequest(BaseModel):
    owner: AgentName | None = None


class CaseMessageRequest(BaseModel):
    kind: Literal["reply", "note"]  # reply = additional comment to the customer; note = work note
    text: str = Field(min_length=1, max_length=2000)


class SettingsRequest(BaseModel):
    ai_paused: bool


class ApprovalRequest(BaseModel):
    note: str = Field(default="", max_length=1000)


class VoiceTokenResponse(BaseModel):
    token: str
    model: str
    expires_at: str
    new_session_expires_at: str


MINUTE_S = 60
HOUR_S = 60 * 60
UPDATES_PER_MINUTE = 90  # the widget polls every 2 s while a person is involved (30 a minute)


def client_ip(request: Request, trusted_header: str) -> str:
    """The socket address, unless a proxy that overwrites `trusted_header` is in front (see config)."""
    if trusted_header:
        forwarded = request.headers.get(trusted_header, "").strip()
        if forwarded:
            return forwarded
    return request.client.host if request.client else "unknown"


def _too_many(wait_s: float, what: str) -> HTTPException:
    seconds = max(1, math.ceil(wait_s))
    return HTTPException(429, {"message": f"Too many {what}. Please wait {seconds} seconds and try again.",
                               "retryable": True}, headers={"Retry-After": str(seconds)})


def _voice_issuer(settings: Settings) -> VoiceTokenIssuer | None:
    if not (settings.gemini_api_key and settings.gemini_live_model):
        logger.warning("Voice disabled: GEMINI_API_KEY or GEMINI_LIVE_MODEL is empty")
        return None
    return GeminiVoiceTokenIssuer(settings.gemini_api_key, settings.gemini_live_model,
                                  settings.voice_token_ttl_min, settings.voice_new_session_window_s)


@asynccontextmanager
async def _lifespan(app: FastAPI) -> AsyncIterator[None]:
    """Schema first on one plain connection, then the pool (see the Supabase notes in db.py)."""
    settings: Settings = app.state.settings
    await apply_schema(settings.database_url)
    pool = make_pool(settings.database_url)
    await pool.open()
    records = load_billing()
    embedder = GeminiEmbedder(settings.gemini_api_key, settings.gemini_embed_model, settings.embed_dim)
    app.state.deps = Deps(
        llm=GeminiLLM(settings.gemini_api_key, settings.gemini_classify_model,
                      settings.gemini_answer_model, settings.llm_timeout_s,
                      answer_thinking_level=settings.gemini_answer_thinking_level,
                      fallback_model=settings.gemini_fallback_model),
        retriever=PgVectorRetriever(pool, embedder),
        records=records,
        ledger=InMemoryRefundLedger(records.refunds),
        tickets=InMemoryTicketStore(),
        sessions=InMemorySessionStore(),
        settings=settings,
        voice=_voice_issuer(settings),
        workspaces=DemoWorkspaces(records.refunds, seed_inbox),
        persistence=PgPersistence(pool),
    )
    try:
        yield
    finally:
        await pool.close()


def get_deps(request: Request) -> Deps:
    return request.app.state.deps


async def _sse(req: ChatRequest, deps: Deps, lock: asyncio.Lock, ip: str,
               workspace_id: str) -> AsyncIterator[dict[str, str]]:
    """Every stream ends with `done`, even when something unexpected fails mid-turn.

    Turns on one session run one at a time, so a second tab or a voice call during a typed turn
    waits instead of overwriting the first turn's state (review M2, log L13).
    """
    try:
        async with lock:
            async for event in run_turn(req.session_id, req.message, deps, client_ip=ip,
                                        workspace_id=req.workspace_id or req.session_id):
                yield event.to_sse()
    except Exception:
        logger.exception("Chat turn failed for session %s", req.session_id)
        yield ErrorEvent(code="internal_error", message="Something went wrong on our side.", retryable=True).to_sse()
        yield DoneEvent(session_id=req.session_id).to_sse()
    finally:
        await _save_quietly(deps, workspace_id)


async def _save_quietly(deps: Deps, workspace_id: str) -> None:
    """A failed save must never fail the customer's turn or the agent's action; it is logged."""
    try:
        await save_workspace(deps, workspace_id)
    except Exception:
        logger.exception("Saving demo company %s failed", workspace_id)


def create_app(deps: Deps | None = None, settings: Settings | None = None) -> FastAPI:
    """Pass `deps` to skip startup wiring (tests inject fakes; no database or Gemini)."""
    settings = settings or (deps.settings if deps else get_settings())
    app = FastAPI(title="Customer Support Agent", lifespan=None if deps else _lifespan)
    app.state.settings = settings
    if deps is not None:
        app.state.deps = deps
    app.add_middleware(
        CORSMiddleware,
        allow_origins=[settings.frontend_origin],
        allow_methods=["GET", "POST"],
        allow_headers=["*"],
    )

    chat_per_session = SlidingWindowLimiter(settings.rate_limit_per_minute, MINUTE_S)
    chat_per_ip = SlidingWindowLimiter(settings.rate_limit_ip_per_minute, MINUTE_S)
    voice_per_ip = SlidingWindowLimiter(settings.voice_tokens_per_hour, HOUR_S)
    session_locks: dict[str, asyncio.Lock] = {}

    def lock_for(session_id: str) -> asyncio.Lock:
        if session_id not in session_locks:
            session_locks[session_id] = asyncio.Lock()
        return session_locks[session_id]

    @app.get("/health")
    async def health() -> dict[str, str]:
        """Also used to warm the free Render instance before the demo."""
        return {"status": "ok"}

    @app.post("/api/chat")
    async def chat(req: ChatRequest, request: Request, deps: Deps = Depends(get_deps)) -> EventSourceResponse:
        """Capped per session and per IP (log P1). Voice turns come through here too (D29)."""
        ip = client_ip(request, settings.client_ip_header)
        wait = chat_per_ip.check(ip) or chat_per_session.check(req.session_id)
        if wait is not None:
            logger.warning("Chat rate limit hit for session %s", req.session_id)
            raise _too_many(wait, "messages")
        chat_per_ip.add(ip)
        chat_per_session.add(req.session_id)
        workspace_id = req.workspace_id or req.session_id
        await ensure_loaded(deps, workspace_id)
        turn_deps = deps.for_workspace(workspace_id)
        return EventSourceResponse(_sse(req, turn_deps, lock_for(req.session_id), ip, workspace_id))

    @app.post("/api/voice/token", response_model=VoiceTokenResponse)
    async def voice_token(req: VoiceTokenRequest, request: Request, response: Response,
                          deps: Deps = Depends(get_deps)) -> VoiceTokenResponse:
        """Single-use, short-lived token with the model and prompt locked (app/voice.py). Never the real key."""
        if console.in_human_mode(deps, req.session_id):  # a person has the chat; the Live model must not answer
            raise HTTPException(409, {"message": "A member of our team is in this chat. Please continue in text.",
                                      "retryable": False})
        if deps.voice is None:
            raise HTTPException(503, {"message": "Voice isn't available on this server.", "retryable": False})
        wait = voice_per_ip.hit(client_ip(request, settings.client_ip_header))
        if wait is not None:
            raise _too_many(wait, "voice sessions")
        try:
            minted = await deps.voice.mint(req.session_id)
        except VoiceTokenError:
            logger.exception("Voice token mint failed for session %s", req.session_id)
            raise HTTPException(503, {"message": "Voice couldn't start. Please try again in a moment.", "retryable": True}) from None
        response.headers["Cache-Control"] = "no-store"
        return VoiceTokenResponse(token=minted.token, model=minted.model, expires_at=minted.expires_at.isoformat(),
                                  new_session_expires_at=minted.new_session_expires_at.isoformat())

    updates_per_session = SlidingWindowLimiter(UPDATES_PER_MINUTE, MINUTE_S)

    @app.get("/api/sessions/{session_id}/updates")
    async def session_updates(session_id: Annotated[str, Path(min_length=8, max_length=64, pattern=r"^[A-Za-z0-9_-]+$")],
                              after: Annotated[int, Query(ge=0)] = 0,
                              workspace_id: Annotated[str | None, Query(min_length=8, max_length=64,
                                                                        pattern=r"^[A-Za-z0-9_-]+$")] = None,
                              deps: Deps = Depends(get_deps)) -> dict[str, Any]:
        """Human messages and decisions for the customer's widget. Knowing the session id is the only key,
        the same as for /api/chat (log L11)."""
        wait = updates_per_session.hit(session_id)
        if wait is not None:
            raise _too_many(wait, "update checks")
        if workspace_id:  # after a restart the widget's poll is often the first request for its chat
            await ensure_loaded(deps, workspace_id)
        if console.hand_back_if_idle(deps, session_id) and workspace_id:
            await _save_quietly(deps, workspace_id)
        return console.updates(deps, session_id, after)

    @app.get("/api/help")
    async def help_index() -> dict[str, Any]:
        """The help center the AI links to (log D45). Public, read only."""
        return {"articles": [{"doc": a.doc, "title": a.title, "sections": [s.heading for s in a.sections]}
                             for a in load_help()]}

    @app.get("/api/help/{doc}")
    async def help_article(doc: Annotated[str, Path(min_length=1, max_length=40, pattern=r"^[a-z0-9_-]+$")]
                           ) -> dict[str, object]:
        article = find_article(doc)
        if article is None:
            raise HTTPException(404, {"message": "No such help article."})
        return article.as_dict()

    _register_console(app, lock_for)
    return app


@dataclass(frozen=True)
class DeskCall:
    """The visitor's company and the person acting in it, from the desk's headers (PLAN.md decisions 2, 3)."""

    deps: Deps
    actor: console.Actor


async def desk_call(
    request: Request,
    x_workspace_id: Annotated[str, Header(min_length=8, max_length=64, pattern=r"^[A-Za-z0-9_-]+$")],
    x_desk_role: Annotated[Role, Header()],
    x_desk_name: Annotated[str, Header(min_length=1, max_length=60, pattern=r"\S")],
) -> AsyncIterator[DeskCall]:
    """Every desk route. A workspace id is an unguessable browser-held id, like a chat session id (L11).
    Loads the company before the route and saves it after (desk/persistence.py)."""
    deps: Deps = request.app.state.deps
    await ensure_loaded(deps, x_workspace_id)
    yield DeskCall(deps.for_workspace(x_workspace_id), console.Actor(name=x_desk_name.strip(), role=x_desk_role))
    await _save_quietly(deps, x_workspace_id)


ConsoleSessionId = Annotated[str, Path(min_length=8, max_length=64, pattern=r"^[A-Za-z0-9_-]+$")]
TicketId = Annotated[str, Path(min_length=3, max_length=40, pattern=r"^[A-Za-z0-9_-]+$")]
Desk = Annotated[DeskCall, Depends(desk_call)]


def _run(action: Callable[[], Any]) -> Any:
    try:
        return action()
    except console.ConsoleError as exc:
        raise HTTPException(exc.status, {"reason": exc.reason, **exc.data}) from None


def _register_console(app: FastAPI, lock_for: Callable[[str], asyncio.Lock]) -> None:
    """Routes for the support team (log D41, D47). Changes to a chat take that chat's turn lock, so a decision or
    a takeover never overwrites a turn that is running."""

    @app.get("/api/agent/tickets")
    async def agent_tickets(desk: Desk) -> dict[str, Any]:
        return {"tickets": console.list_tickets(desk.deps)}

    @app.post("/api/agent/tickets/{ticket_id}/decision")
    async def agent_decision(ticket_id: TicketId, req: DecisionRequest, desk: Desk) -> dict[str, Any]:
        ticket = _run(lambda: console.locate(desk.deps, ticket_id))
        async with lock_for(ticket.packet.get("session_id") or ticket_id):
            data = _run(lambda: console.decide(desk.deps, desk.actor, ticket_id, req.decision, req.amount_usd,
                                               req.note, req.internal_note, req.close_reason))
        logger.info("Ticket %s: %s by %s (%s)", ticket_id, req.decision, desk.actor.name, desk.actor.role)
        return data

    @app.post("/api/agent/tickets/{ticket_id}/assign")
    async def agent_assign(ticket_id: TicketId, req: AssignRequest, desk: Desk) -> dict[str, Any]:
        return _run(lambda: console.assign(desk.deps, desk.actor, ticket_id, req.owner))

    @app.post("/api/agent/tickets/{ticket_id}/messages")
    async def agent_case_message(ticket_id: TicketId, req: CaseMessageRequest, desk: Desk) -> dict[str, Any]:
        ticket = _run(lambda: console.locate(desk.deps, ticket_id))
        async with lock_for(ticket.packet.get("session_id") or ticket_id):
            return _run(lambda: console.add_message(desk.deps, desk.actor, ticket_id, req.kind, req.text))

    @app.post("/api/agent/tickets/{ticket_id}/request-approval")
    async def agent_request_approval(ticket_id: TicketId, req: ApprovalRequest, desk: Desk) -> dict[str, Any]:
        return _run(lambda: console.request_approval(desk.deps, desk.actor, ticket_id, req.note))

    @app.get("/api/agent/conversations")
    async def agent_conversations(desk: Desk) -> dict[str, Any]:
        return {"conversations": console.list_conversations(desk.deps)}

    @app.get("/api/agent/conversations/{session_id}")
    async def agent_conversation(session_id: ConsoleSessionId, desk: Desk) -> dict[str, Any]:
        return _run(lambda: console.conversation(desk.deps, session_id))

    @app.post("/api/agent/conversations/{session_id}/takeover")
    async def agent_takeover(session_id: ConsoleSessionId, req: TakeoverRequest, desk: Desk) -> dict[str, Any]:
        async with lock_for(session_id):
            state = _run(lambda: console.take_over(desk.deps, desk.actor, session_id, req.force))
        return {"mode": state.mode, "human_agent": state.human_agent}

    @app.post("/api/agent/conversations/{session_id}/messages")
    async def agent_message(session_id: ConsoleSessionId, req: HumanMessageRequest, desk: Desk) -> dict[str, Any]:
        async with lock_for(session_id):
            state = _run(lambda: console.send_message(desk.deps, desk.actor, session_id, req.text))
        return {"mode": state.mode}

    @app.post("/api/agent/conversations/{session_id}/release")
    async def agent_release(session_id: ConsoleSessionId, desk: Desk) -> dict[str, Any]:
        async with lock_for(session_id):
            state = _run(lambda: console.release(desk.deps, desk.actor, session_id))
        return {"mode": state.mode}

    @app.get("/api/agent/settings")
    async def agent_settings(desk: Desk) -> dict[str, Any]:
        return console.settings(desk.deps)

    @app.post("/api/agent/settings")
    async def agent_set_settings(req: SettingsRequest, desk: Desk) -> dict[str, Any]:
        return _run(lambda: console.set_ai_paused(desk.deps, desk.actor, req.ai_paused))

    @app.get("/api/agent/audit")
    async def agent_audit(desk: Desk) -> dict[str, Any]:
        return {"events": _run(lambda: console.audit_events(desk.deps, desk.actor))}


app = create_app()

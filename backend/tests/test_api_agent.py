"""The Support Desk API: one visitor's company, roles, ticket queue, override and human decisions (D40, D41, D47).

Runs through HTTP with injected fakes, like test_api_chat. No Gemini, no database.
"""

from dataclasses import replace

import httpx
import pytest

from app.desk.seed import seed_inbox
from app.main import create_app
from app.tools.stores import DemoWorkspaces
from tests.test_api_chat import _parse_sse
from tests.test_orchestrator import DEV, MAYA, C, make_deps

WORKSPACE = "visitor-a1"
SID = "session-0001"


def desk(role: str = "lead", name: str = "Kim", workspace: str = WORKSPACE) -> dict[str, str]:
    """Headers the desk sends: which visitor's company, and who is acting in which role."""
    return {"X-Workspace-Id": workspace, "X-Desk-Role": role, "X-Desk-Name": name}


AUTH = desk()


def _app(*script, workspaces: bool = True):
    deps = make_deps(*script)
    if workspaces:
        deps = replace(deps, workspaces=DemoWorkspaces(deps.records.refunds, seed_inbox))
    return create_app(deps=deps), deps


async def _call(app, method: str, path: str, **kwargs) -> httpx.Response:
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        return await client.request(method, path, **kwargs)


async def _chat(app, message: str = "refund $30", sid: str = SID, workspace: str = "visitor-a1") -> list:
    response = await _call(app, "POST", "/api/chat",
                           json={"session_id": sid, "workspace_id": workspace, "message": message})
    return _parse_sse(response.text)


def _ticket_id(events: list) -> str:
    return next(data["ticket_id"] for name, data in events if name == "escalation")


# --- who is acting ----------------------------------------------------------

@pytest.mark.parametrize("headers", [
    {}, {"X-Workspace-Id": "bad id!", "X-Desk-Role": "lead", "X-Desk-Name": "Kim"},
    {"X-Workspace-Id": WORKSPACE, "X-Desk-Role": "owner", "X-Desk-Name": "Kim"},
    {"X-Workspace-Id": WORKSPACE, "X-Desk-Role": "lead", "X-Desk-Name": " "},
])
async def test_desk_needs_a_workspace_a_known_role_and_a_name(headers):
    app, _ = _app()
    assert (await _call(app, "GET", "/api/agent/tickets", headers=headers)).status_code == 422


async def test_each_visitor_sees_only_their_own_company():  # closes L46
    app, _ = _app(C("refund_request", amount_usd=30, **MAYA), C("refund_request", amount_usd=80, **MAYA))
    mine = _ticket_id(await _chat(app, workspace=WORKSPACE))
    theirs = _ticket_id(await _chat(app, "refund $80", sid="session-b001", workspace="visitor-b1"))
    listed = [t["ticket_id"] for t in (await _call(app, "GET", "/api/agent/tickets", headers=AUTH)).json()["tickets"]]
    assert mine in listed and theirs not in listed
    assert (await _call(app, "GET", "/api/agent/conversations/session-b001", headers=AUTH)).status_code == 404
    decided = await _call(app, "POST", f"/api/agent/tickets/{theirs}/decision", headers=AUTH,
                          json={"decision": "approve", "amount_usd": 80, "note": "n"})
    assert decided.status_code == 404


async def test_a_support_agent_cannot_decide_a_refund_and_the_refusal_is_audited():
    app, deps = _app(C("refund_request", amount_usd=30, **MAYA))
    ticket_id = _ticket_id(await _chat(app))
    refused = await _call(app, "POST", f"/api/agent/tickets/{ticket_id}/decision", headers=desk("agent", "Alex"),
                          json={"decision": "approve", "amount_usd": 30, "note": "n"})
    assert refused.status_code == 403
    audit = (await _call(app, "GET", "/api/agent/audit", headers=desk("admin", "Sam"))).json()["events"]
    assert (audit[0]["actor"], audit[0]["action"], audit[0]["allowed"]) == ("Alex", "decide_refund", False)
    assert (await _call(app, "GET", "/api/agent/audit", headers=desk("agent", "Alex"))).status_code == 403


async def test_an_approver_cannot_go_over_their_limit_but_a_lead_can():
    app, deps = _app(C("refund_request", amount_usd=700, charge_ref="in_d1", **DEV))
    ticket_id = _ticket_id(await _chat(app, "refund $700 on in_d1"))
    body = {"decision": "approve", "amount_usd": 700, "note": "Unused seats"}
    over = await _call(app, "POST", f"/api/agent/tickets/{ticket_id}/decision", headers=desk("approver"), json=body)
    assert over.status_code == 403 and over.json()["detail"]["reason"] == "over_role_limit"
    assert (await _call(app, "POST", f"/api/agent/tickets/{ticket_id}/decision", headers=desk("lead", "Priya"),
                        json=body)).status_code == 200


async def test_decisions_are_recorded_under_the_acting_person():
    app, deps = _app(C("refund_request", amount_usd=30, **MAYA))
    ticket_id = _ticket_id(await _chat(app))
    response = await _call(app, "POST", f"/api/agent/tickets/{ticket_id}/decision", headers=desk("approver", "Kim"),
                           json={"decision": "approve", "amount_usd": 30, "note": "Seat removed",
                                 "internal_note": "Within policy"})
    assert response.status_code == 200
    resolution = response.json()["resolution"]
    assert (resolution["reviewer"], resolution["internal_note"]) == ("Kim", "Within policy")


# --- tickets ----------------------------------------------------------------

async def test_ticket_list_tags_ai_tickets_and_includes_the_seeded_inbox():
    app, _ = _app(C("refund_request", amount_usd=30, **MAYA), C("wants_human"))
    await _chat(app, sid="session-a001")
    await _chat(app, "a person please", sid="session-a002")
    rows = (await _call(app, "GET", "/api/agent/tickets", headers=AUTH)).json()["tickets"]
    ai = [r for r in rows if r["source"] == "ai_agent"]
    assert {r["team"] for r in ai} == {"billing", "general"}
    assert {r["source"] for r in rows} >= {"ai_agent", "email", "staff"}  # a new company starts with other tickets
    billing = next(r for r in ai if r["team"] == "billing")
    assert billing["packet"]["triage"]["verdict"] == "within_policy"
    assert billing["customer"]["email"] == "maya@example.com"


async def test_approving_a_refund_writes_it_and_tells_the_customer():
    app, deps = _app(C("refund_request", amount_usd=30, **MAYA))
    ticket_id = _ticket_id(await _chat(app))
    response = await _call(app, "POST", f"/api/agent/tickets/{ticket_id}/decision", headers=AUTH,
                           json={"reviewer": "Kim", "decision": "approve", "amount_usd": 30, "note": "Seat removed"})
    assert response.status_code == 200
    ws = deps.workspaces.stores_for("visitor-a1")
    ledger, tickets, outbox = ws.ledger, ws.tickets, ws.outbox
    [refund] = [r for r in ledger.refunds_for("u_1001") if r.refund_id == response.json()["refund"]["refund_id"]]
    assert (refund.amount_usd, refund.kind) == (30.0, "within_policy")
    assert tickets.get(ticket_id).status == "resolved"
    assert [n.kind for n in outbox.for_user("u_1001")] == ["request_filed", "refund_approved"]
    update = (await _call(app, "GET", f"/api/sessions/{SID}/updates?after=0")).json()
    [entry] = update["entries"]
    assert entry["role"] == "system" and "approved a refund of $30.00" in entry["text"] and "Kim" in entry["text"]
    assert update["mode"] == "bot"
    assert deps.sessions.get(SID).open_ticket_id is None


async def test_denying_a_refund_writes_nothing_and_shares_the_note():
    app, deps = _app(C("refund_request", amount_usd=80, **MAYA))
    ticket_id = _ticket_id(await _chat(app, "refund $80"))
    response = await _call(app, "POST", f"/api/agent/tickets/{ticket_id}/decision", headers=AUTH,
                           json={"reviewer": "Kim", "decision": "deny", "note": "Seats were used all month"})
    assert response.status_code == 200 and response.json()["refund"] is None
    ws = deps.workspaces.stores_for("visitor-a1")
    ledger, _, outbox = ws.ledger, ws.tickets, ws.outbox
    assert len(ledger.refunds_for("u_1001")) == len([r for r in deps.records.refunds if r.user_id == "u_1001"])
    assert outbox.for_user("u_1001")[-1].kind == "refund_denied"
    entries = (await _call(app, "GET", f"/api/sessions/{SID}/updates?after=0")).json()["entries"]
    assert "Seats were used all month" in entries[-1]["text"]


async def test_a_bad_decision_is_refused_with_its_reason():
    app, _ = _app(C("refund_request", amount_usd=30, **MAYA))
    ticket_id = _ticket_id(await _chat(app))
    over = await _call(app, "POST", f"/api/agent/tickets/{ticket_id}/decision", headers=AUTH,
                       json={"reviewer": "Kim", "decision": "approve", "amount_usd": 500, "note": "n"})
    assert over.status_code == 409 and over.json()["detail"]["reason"] == "over_remaining_amount"
    missing = await _call(app, "POST", "/api/agent/tickets/tk_missing/decision", headers=AUTH,
                          json={"reviewer": "Kim", "decision": "deny", "note": "n"})
    assert missing.status_code == 404


async def test_resolving_a_non_refund_ticket_posts_an_update():
    app, _ = _app(C("wants_human"))
    ticket_id = _ticket_id(await _chat(app, "a person please"))
    response = await _call(app, "POST", f"/api/agent/tickets/{ticket_id}/decision", headers=AUTH,
                           json={"reviewer": "Kim", "decision": "resolve", "note": "Called the customer back"})
    assert response.status_code == 200
    entries = (await _call(app, "GET", f"/api/sessions/{SID}/updates?after=0")).json()["entries"]
    assert "Called the customer back" in entries[-1]["text"]


# --- conversations and override ---------------------------------------------

async def test_conversation_shows_the_whole_chat_and_its_tickets():
    app, _ = _app(C("refund_request", amount_usd=30, **MAYA))
    ticket_id = _ticket_id(await _chat(app))
    listing = (await _call(app, "GET", "/api/agent/conversations", headers=AUTH)).json()["conversations"]
    assert [c["session_id"] for c in listing] == [SID]
    detail = (await _call(app, "GET", f"/api/agent/conversations/{SID}", headers=AUTH)).json()
    assert [e["role"] for e in detail["entries"]] == ["customer", "assistant"]
    assert detail["account"]["email"] == "maya@example.com" and detail["mode"] == "awaiting_human"
    assert [t["ticket_id"] for t in detail["tickets"]] == [ticket_id]


async def test_takeover_silences_the_ai_until_handed_back():
    app, deps = _app(C("wants_human"), C("other"))
    await _chat(app, "a person please")
    taken = await _call(app, "POST", f"/api/agent/conversations/{SID}/takeover", headers=desk("agent", "Alex"),
                        json={"agent_name": "Alex"})
    assert taken.status_code == 200
    sent = await _call(app, "POST", f"/api/agent/conversations/{SID}/messages", headers=desk("agent", "Alex"),
                       json={"agent_name": "Alex", "text": "Hi, I'm Alex. How can I help?"})
    assert sent.status_code == 200

    silent = await _chat(app, "thanks Alex")
    assert [name for name, _ in silent] == ["done"]
    update = (await _call(app, "GET", f"/api/sessions/{SID}/updates?after=0")).json()
    assert update["mode"] == "human" and update["human_agent"] == "Alex"
    assert [(e["role"], e["author"]) for e in update["entries"]] == [("system", None), ("human_agent", "Alex")]
    assert all(e["role"] != "customer" for e in update["entries"])  # the widget already shows its own messages

    voice = await _call(app, "POST", "/api/voice/token", json={"session_id": SID})
    assert voice.status_code == 409

    released = await _call(app, "POST", f"/api/agent/conversations/{SID}/release", headers=desk("agent", "Alex"), json={})
    assert released.status_code == 200 and released.json()["mode"] == "awaiting_human"  # the ticket is still open
    back = await _chat(app, "hello again")
    assert any(name == "token" for name, _ in back)
    history = [role for role, _ in deps.sessions.get(SID).history]
    assert "human agent" in history


async def test_messages_need_a_takeover_first_and_an_existing_chat():
    app, _ = _app(C("other"))
    await _chat(app, "hi")
    early = await _call(app, "POST", f"/api/agent/conversations/{SID}/messages", headers=AUTH,
                        json={"agent_name": "Alex", "text": "hello"})
    assert early.status_code == 409
    unknown = await _call(app, "POST", "/api/agent/conversations/session-none/takeover", headers=AUTH,
                          json={"agent_name": "Alex"})
    assert unknown.status_code == 404


async def test_updates_only_return_entries_after_the_cursor():
    app, _ = _app(C("wants_human"))
    await _chat(app, "a person please")
    await _call(app, "POST", f"/api/agent/conversations/{SID}/takeover", headers=AUTH, json={"agent_name": "Alex"})
    first = (await _call(app, "GET", f"/api/sessions/{SID}/updates?after=0")).json()["entries"]
    later = (await _call(app, "GET", f"/api/sessions/{SID}/updates?after={first[-1]['seq']}")).json()["entries"]
    assert len(first) == 1 and later == []
    unknown = (await _call(app, "GET", "/api/sessions/session-none/updates?after=0")).json()
    assert unknown == {"mode": "bot", "human_agent": None, "entries": []}

"""A visitor's demo company and chats survive a server restart (PLAN.md phase 3).

A "restart" is a second app with fresh in-memory stores sharing the first app's persistence.
"""

from dataclasses import replace

from app.desk.persistence import MemoryPersistence
from app.desk.seed import seed_inbox
from app.main import create_app
from app.tools.stores import DemoWorkspaces
from tests.test_api_agent import SID, WORKSPACE, _call, _chat, _ticket_id, desk
from tests.test_orchestrator import MAYA, C, make_deps


def _app(persistence, *script):
    deps = make_deps(*script)
    deps = replace(deps, workspaces=DemoWorkspaces(deps.records.refunds, seed_inbox), persistence=persistence)
    return create_app(deps=deps), deps


async def test_cases_chats_decisions_and_audit_survive_a_restart():
    store = MemoryPersistence()
    app, _ = _app(store, C("refund_request", amount_usd=30, **MAYA))
    ticket_id = _ticket_id(await _chat(app))
    await _call(app, "POST", f"/api/agent/tickets/{ticket_id}/messages", headers=desk("agent", "Alex"),
                json={"kind": "note", "text": "Seat removed on the 3rd"})
    await _call(app, "POST", f"/api/agent/tickets/{ticket_id}/decision", headers=desk("approver", "Kim"),
                json={"decision": "approve", "amount_usd": 30, "note": "Done"})

    restarted, deps2 = _app(store)
    rows = {t["ticket_id"]: t for t in (await _call(restarted, "GET", "/api/agent/tickets", headers=desk())).json()["tickets"]}
    assert rows[ticket_id]["status"] == "resolved" and rows[ticket_id]["messages"][0]["text"] == "Seat removed on the 3rd"
    assert len([t for t in rows.values() if t["source"] == "email"]) == 2  # the seeded inbox was not seeded twice
    chat = (await _call(restarted, "GET", f"/api/agent/conversations/{SID}", headers=desk())).json()
    assert [e["role"] for e in chat["entries"]][:2] == ["customer", "assistant"]
    audit = (await _call(restarted, "GET", "/api/agent/audit", headers=desk("admin", "Sam"))).json()["events"]
    assert [e["action"] for e in audit][:2] == ["approve", "note"]
    refunds = deps2.workspaces.stores_for(WORKSPACE).ledger.refunds_for("u_1001")
    assert any(r.reason.startswith("Approved by Kim") for r in refunds)


async def test_a_chat_keeps_its_place_after_a_restart():
    store = MemoryPersistence()
    app, _ = _app(store, C("provide_identity", **MAYA))
    await _chat(app, "maya@example.com 4242")
    restarted, deps2 = _app(store, C("refund_status"))
    await _call(restarted, "GET", "/api/agent/tickets", headers=desk())  # the desk loads the company
    assert deps2.sessions.get(SID).account.user_id == "u_1001"           # still verified, no need to ask again


async def test_the_widget_poll_loads_its_chat_after_a_restart():
    store = MemoryPersistence()
    app, _ = _app(store, C("wants_human"))
    await _chat(app, "a person please")
    await _call(app, "POST", f"/api/agent/conversations/{SID}/takeover", headers=desk("agent", "Alex"), json={})
    restarted, _ = _app(store)
    update = (await _call(restarted, "GET", f"/api/sessions/{SID}/updates?after=0&workspace_id={WORKSPACE}")).json()
    assert update["mode"] == "human" and update["human_agent"] == "Alex"


async def test_without_persistence_nothing_is_stored_and_nothing_breaks():
    app, deps = _app(None, C("refund_request", amount_usd=30, **MAYA))
    assert _ticket_id(await _chat(app))

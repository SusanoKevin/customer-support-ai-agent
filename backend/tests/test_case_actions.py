"""Support Desk case actions an agent needs for a shift: assign, comment or work note, request approval,
no silent close of a refund case, queue order, and chat work counted on the case (P23 to P25)."""

from tests.test_api_agent import SID, WORKSPACE, _app, _call, _chat, _ticket_id, desk
from tests.test_orchestrator import MAYA, C

ALEX = desk("agent", "Alex")


async def _tickets(app, headers=ALEX) -> dict:
    rows = (await _call(app, "GET", "/api/agent/tickets", headers=headers)).json()["tickets"]
    return {r["ticket_id"]: r for r in rows}


async def test_an_agent_assigns_a_case_to_themselves_and_releases_it():
    app, _ = _app(C("refund_request", amount_usd=30, **MAYA))
    ticket_id = _ticket_id(await _chat(app))
    assert (await _call(app, "POST", f"/api/agent/tickets/{ticket_id}/assign", headers=ALEX, json={"owner": "Alex"})).status_code == 200
    assert (await _tickets(app))[ticket_id]["owner"] == "Alex"
    await _call(app, "POST", f"/api/agent/tickets/{ticket_id}/assign", headers=ALEX, json={"owner": None})
    assert (await _tickets(app))[ticket_id]["owner"] is None


async def test_a_work_note_stays_internal_and_does_not_start_the_response_clock():
    app, _ = _app(C("refund_request", amount_usd=30, **MAYA))
    ticket_id = _ticket_id(await _chat(app))
    sent = await _call(app, "POST", f"/api/agent/tickets/{ticket_id}/messages", headers=ALEX,
                       json={"kind": "note", "text": "Checked seats: 2 removed on the 3rd"})
    assert sent.status_code == 200
    row = (await _tickets(app))[ticket_id]
    assert row["messages"][0]["kind"] == "note" and row["first_human_reply_at"] is None
    customer = (await _call(app, "GET", f"/api/sessions/{SID}/updates?after=0")).json()["entries"]
    assert all("Checked seats" not in e["text"] for e in customer)


async def test_a_comment_on_a_chat_case_reaches_the_chat_and_starts_the_clock():
    app, _ = _app(C("refund_request", amount_usd=30, **MAYA))
    ticket_id = _ticket_id(await _chat(app))
    await _call(app, "POST", f"/api/agent/tickets/{ticket_id}/messages", headers=ALEX,
                json={"kind": "reply", "text": "We're on it, Maya."})
    customer = (await _call(app, "GET", f"/api/sessions/{SID}/updates?after=0")).json()["entries"]
    assert (customer[-1]["role"], customer[-1]["author"], customer[-1]["text"]) == ("human_agent", "Alex", "We're on it, Maya.")
    assert (await _tickets(app))[ticket_id]["first_human_reply_at"] is not None


async def test_a_comment_on_an_email_case_goes_to_the_email_on_file():
    app, deps = _app()
    email_case = next(t for t in (await _tickets(app)).values() if t["source"] == "email" and t["user_id"] == "u_1001")
    sent = await _call(app, "POST", f"/api/agent/tickets/{email_case['ticket_id']}/messages", headers=ALEX,
                       json={"kind": "reply", "text": "Yes, seats are prorated daily."})
    assert sent.status_code == 200 and sent.json()["delivered_to"] == "email"
    [notice] = deps.workspaces.stores_for(WORKSPACE).outbox.for_user("u_1001")
    assert notice.kind == "case_reply" and "prorated daily" in notice.body and notice.to == "maya@example.com"


async def test_a_comment_with_no_way_to_reach_the_customer_is_refused():
    app, _ = _app(C("wants_human"))
    ticket_id = _ticket_id(await _chat(app, "a person please"))
    # the chat is the only channel; once the session is gone there is nowhere to send
    app.state.deps.sessions._sessions = {}
    refused = await _call(app, "POST", f"/api/agent/tickets/{ticket_id}/messages", headers=ALEX,
                          json={"kind": "reply", "text": "hello?"})
    assert refused.status_code == 409 and refused.json()["detail"]["reason"] == "no_channel"


async def test_an_agent_requests_approval_and_approvers_see_it():
    app, _ = _app(C("refund_request", amount_usd=30, **MAYA))
    ticket_id = _ticket_id(await _chat(app))
    assert (await _call(app, "POST", f"/api/agent/tickets/{ticket_id}/request-approval", headers=ALEX,
                        json={"note": "Seat removed, within policy"})).status_code == 200
    row = (await _tickets(app, desk("approver", "Kim")))[ticket_id]
    assert row["approval_requested_by"] == "Alex"
    assert row["messages"][-1]["kind"] == "note" and "approval" in row["messages"][-1]["text"].lower()


async def test_an_agent_cannot_close_a_refund_case_without_a_reason():
    app, _ = _app(C("refund_request", amount_usd=30, **MAYA))
    ticket_id = _ticket_id(await _chat(app))
    body = {"decision": "resolve", "note": "Closing"}
    silent = await _call(app, "POST", f"/api/agent/tickets/{ticket_id}/decision", headers=ALEX, json=body)
    assert silent.status_code == 403 and silent.json()["detail"]["reason"] == "needs_approver"
    withdrawn = await _call(app, "POST", f"/api/agent/tickets/{ticket_id}/decision", headers=ALEX,
                            json=body | {"close_reason": "customer_withdrew"})
    assert withdrawn.status_code == 200


async def test_open_cases_are_ordered_by_priority_then_oldest_first():
    app, _ = _app(C("refund_request", amount_usd=30, **MAYA))
    await _chat(app)
    rows = [r for r in (await _call(app, "GET", "/api/agent/tickets", headers=ALEX)).json()["tickets"]
            if r["status"] == "open" and r["priority"] == "normal"]
    created = [r["created_at"] for r in rows]
    assert created == sorted(created)  # the customer who has waited longest comes first


async def test_taking_over_a_chat_assigns_its_case_and_chat_replies_land_on_it():
    app, _ = _app(C("refund_request", amount_usd=30, **MAYA))
    ticket_id = _ticket_id(await _chat(app))
    await _call(app, "POST", f"/api/agent/conversations/{SID}/takeover", headers=ALEX, json={})
    await _call(app, "POST", f"/api/agent/conversations/{SID}/messages", headers=ALEX, json={"text": "Hi Maya"})
    row = (await _tickets(app))[ticket_id]
    assert row["owner"] == "Alex" and row["first_human_reply_at"] is not None
    assert row["messages"][-1]["text"] == "Hi Maya"


async def test_closing_an_email_case_emails_the_note():
    app, deps = _app()
    email_case = next(t for t in (await _tickets(app)).values() if t["source"] == "email" and t["user_id"] == "u_1001")
    closed = await _call(app, "POST", f"/api/agent/tickets/{email_case['ticket_id']}/decision", headers=ALEX,
                         json={"decision": "resolve", "note": "Added 2 seats from today."})
    assert closed.status_code == 200
    [notice] = deps.workspaces.stores_for(WORKSPACE).outbox.for_user("u_1001")
    assert notice.kind == "case_reply" and "Added 2 seats" in notice.body


async def test_a_case_summary_shows_the_problem_not_the_last_line():  # P17
    app, _ = _app(C("other"), C("wants_human"))
    await _chat(app, "My billing page will not load and I am about to cancel.")
    ticket_id = _ticket_id(await _chat(app, "That did not help. Get me someone."))
    summary = (await _tickets(app))[ticket_id]["summary"]
    assert "billing page will not load" in summary


async def test_every_case_has_a_response_due_time_from_its_tier_and_priority():  # P19
    from datetime import datetime
    app, _ = _app(C("refund_request", amount_usd=30, **MAYA))
    ticket_id = _ticket_id(await _chat(app))
    row = (await _tickets(app))[ticket_id]
    due = datetime.fromisoformat(row["response_due_at"]) - datetime.fromisoformat(row["created_at"])
    assert due.total_seconds() == 4 * 3600  # Pro: respond within 4 hours

"""Snapshots: every record a visitor's demo company holds survives a JSON round trip (PLAN.md phase 3)."""

import json
from datetime import UTC, date, datetime

from app.agent.state import AgentState
from app.agent.transcripts import InMemoryTranscriptStore
from app.desk.audit import InMemoryAuditLog
from app.desk.snapshots import (
    restore_session, restore_transcript, restore_workspace, snapshot_session, snapshot_transcript, snapshot_workspace,
)
from app.tools.accounts import find_account
from app.tools.actions import add_ticket_message, assign_ticket, create_ticket
from app.tools.billing import Refund
from app.tools.stores import InMemoryOutbox, InMemoryRefundLedger, InMemoryTicketStore, Notice, Workspace
from tests.test_orchestrator import C

T0 = datetime(2026, 11, 28, 9, 0, tzinfo=UTC)


def _workspace() -> Workspace:
    ws = Workspace(InMemoryRefundLedger(()), InMemoryTicketStore(), InMemoryOutbox(), InMemoryAuditLog())
    ws.ledger.add(Refund(refund_id="rf_1", charge_id="ch_m1", user_id="u_1001", amount_usd=30.0, reason="r",
                         kind="within_policy", status="pending", created_at=date(2026, 11, 19), reference=None,
                         failure_reason=None, idempotency_key="tk_1:ch_m1"))
    ticket_id = create_ticket(ws.tickets, user_id="u_1001", summary="s", reason="refund_request", priority="normal",
                              team="billing", issue_key="k", packet={"charge_id": "ch_m1", "triage": {"verdict": "within_policy"}},
                              now=T0).data["ticket_id"]
    assign_ticket(ws.tickets, ticket_id=ticket_id, owner="Alex")
    add_ticket_message(ws.tickets, ticket_id=ticket_id, kind="reply", author="Alex", text="hi", now=T0)
    ws.outbox.add(Notice(notice_id="nt_1", user_id="u_1001", to="maya@example.com", kind="case_reply", subject="s",
                         body="b", created_at=date(2026, 11, 28)))
    ws.audit.record(at=T0, actor="Kim", role="approver", action="approve", target=ticket_id, detail="$30.00")
    return ws


def test_a_workspace_survives_a_json_round_trip():
    ws = _workspace()
    data = json.loads(json.dumps(snapshot_workspace(ws)))
    back = restore_workspace(data)
    assert back.ledger.refunds_for("u_1001") == ws.ledger.refunds_for("u_1001")
    assert back.tickets.all() == ws.tickets.all()
    assert back.outbox.for_user("u_1001") == ws.outbox.for_user("u_1001")
    assert back.audit.recent(10) == ws.audit.recent(10)


def test_a_session_keeps_what_carries_across_turns():
    state = AgentState(session_id="s-1", turn=3, history=(("customer", "hi"), ("assistant", "hello")),
                       account=find_account("u_1001"), identity_failures=1, last_email="maya@example.com",
                       pending=C("refund_request", amount_usd=30), dispute_count=1, mode="human", open_ticket_id="tk_1",
                       human_agent="Alex", focus_charge_id="ch_m1", accounts_tried=("u_1001",), verified_turn=2,
                       new_device=True)
    back = restore_session(json.loads(json.dumps(snapshot_session(state))))
    assert back == state


def test_an_unverified_session_round_trips():
    state = AgentState(session_id="s-2")
    assert restore_session(json.loads(json.dumps(snapshot_session(state)))) == state


def test_a_transcript_keeps_its_entries_workspace_and_sequence():
    store = InMemoryTranscriptStore()
    store.append("s-1", "w-1", "customer", "hi", T0)
    store.append("s-1", "w-1", "human_agent", "hello", T0, author="Alex")
    back = restore_transcript(json.loads(json.dumps(snapshot_transcript(store.get("s-1")))))
    assert back == store.get("s-1")

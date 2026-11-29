"""Support Desk ticket rules: sources, ownership, timestamps, replies vs notes, roles and the audit log.

Pure functions and in-memory stores only. Phase 1 of PLAN.md.
"""

from datetime import UTC, date, datetime, timedelta

import pytest

from app.desk.audit import InMemoryAuditLog
from app.desk.roles import APPROVAL_LIMITS_USD, ROLES, can
from app.tools.actions import add_ticket_message, assign_ticket, create_ticket, decide_refund
from app.tools.base import ToolError
from app.tools.billing import BillingRecords, Charge, PaymentMethod
from app.tools.stores import InMemoryRefundLedger, InMemoryTicketStore

T0 = datetime(2026, 11, 28, 9, 0, tzinfo=UTC)
TODAY = date(2026, 11, 19)
CARD = PaymentMethod(brand="visa", last4="4242", status="active")
CHARGE = Charge(charge_id="ch_m1", user_id="u_1001", invoice_id="in_m1", invoice_period="2026-11", amount_usd=87.0,
                billed_at=date(2026, 11, 5), description="Pro, 3 seats", payment_method=CARD)
RECORDS = BillingRecords(charges=(CHARGE,), refunds=(), disputes=(), subscriptions=())


def _ticket(store, source="ai_agent", packet=None, now=T0):
    return create_ticket(store, user_id="u_1001", summary="Wants $30 back", reason="refund_request",
                         priority="normal", team="billing", issue_key=f"k-{source}-{now.isoformat()}",
                         packet=packet if packet is not None else {"charge_id": "ch_m1", "session_id": "s1"},
                         source=source, now=now).data["ticket_id"]


# --- tickets ---------------------------------------------------------------------

def test_tickets_record_their_source_and_the_time_they_were_filed():
    store = InMemoryTicketStore()
    ai, email = _ticket(store), _ticket(store, source="email")
    assert (store.get(ai).source, store.get(email).source) == ("ai_agent", "email")
    assert store.get(ai).created_at == T0 and store.get(ai).as_dict()["created_at"] == T0.isoformat()


def test_unknown_source_is_refused():
    with pytest.raises(ToolError):
        _ticket(InMemoryTicketStore(), source="fax")


def test_assigning_sets_and_changes_the_owner():
    store = InMemoryTicketStore()
    ticket_id = _ticket(store)
    assert assign_ticket(store, ticket_id=ticket_id, owner="Alex").ok
    assert store.get(ticket_id).owner == "Alex"
    assert assign_ticket(store, ticket_id=ticket_id, owner=None).ok and store.get(ticket_id).owner is None
    assert assign_ticket(store, ticket_id="tk_none", owner="Alex").data == {"reason": "ticket_not_found"}


def test_first_reply_to_the_customer_starts_the_human_clock_but_notes_do_not():
    store = InMemoryTicketStore()
    ticket_id = _ticket(store)
    add_ticket_message(store, ticket_id=ticket_id, kind="note", author="Kim", text="Check seat count", now=T0 + timedelta(minutes=5))
    assert store.get(ticket_id).first_human_reply_at is None
    add_ticket_message(store, ticket_id=ticket_id, kind="reply", author="Kim", text="Looking now", now=T0 + timedelta(minutes=9))
    add_ticket_message(store, ticket_id=ticket_id, kind="reply", author="Kim", text="Done", now=T0 + timedelta(minutes=20))
    ticket = store.get(ticket_id)
    assert ticket.first_human_reply_at == T0 + timedelta(minutes=9)
    assert [(m.kind, m.author) for m in ticket.messages] == [("note", "Kim"), ("reply", "Kim"), ("reply", "Kim")]
    assert ticket.as_dict()["messages"][0]["kind"] == "note"


@pytest.mark.parametrize("kind,text,author", [("shout", "hi", "Kim"), ("note", "  ", "Kim"), ("reply", "hi", " ")])
def test_bad_messages_are_refused(kind, text, author):
    store = InMemoryTicketStore()
    ticket_id = _ticket(store)
    with pytest.raises(ToolError):
        add_ticket_message(store, ticket_id=ticket_id, kind=kind, author=author, text=text, now=T0)


# --- roles -----------------------------------------------------------------------

def test_every_role_has_a_label_and_a_limit():
    assert set(ROLES) == {"agent", "approver", "lead", "admin"} == set(APPROVAL_LIMITS_USD)


@pytest.mark.parametrize("role,action,allowed", [
    ("agent", "reply", True), ("agent", "take_over", True), ("agent", "decide_refund", False),
    ("approver", "decide_refund", True), ("lead", "decide_refund", True), ("admin", "decide_refund", False),
    ("agent", "pause_ai", False), ("lead", "pause_ai", True), ("admin", "pause_ai", True),
    ("agent", "view_audit", False), ("admin", "view_audit", True), ("lead", "assign", True),
])
def test_permissions(role, action, allowed):
    assert can(role, action) is allowed


def test_a_refund_over_the_role_limit_is_refused_and_writes_nothing():
    store, ledger = InMemoryTicketStore(), InMemoryRefundLedger(())
    ticket_id = _ticket(store)
    result = decide_refund(store, ledger, RECORDS, ticket_id=ticket_id, reviewer="Kim", decision="approve",
                           amount_usd=80, note="ok", today=TODAY, now=T0, limit_usd=50.0)
    assert result.data == {"reason": "over_role_limit", "limit_usd": 50.0}
    assert ledger.refunds_for("u_1001") == () and store.get(ticket_id).status == "open"


def test_a_lead_has_no_role_limit():
    store, ledger = InMemoryTicketStore(), InMemoryRefundLedger(())
    ticket_id = _ticket(store)
    assert APPROVAL_LIMITS_USD["lead"] is None
    assert decide_refund(store, ledger, RECORDS, ticket_id=ticket_id, reviewer="Priya", decision="approve",
                         amount_usd=87, note="ok", today=TODAY, now=T0, limit_usd=None).ok


def test_the_decision_and_internal_note_are_kept_apart():
    store, ledger = InMemoryTicketStore(), InMemoryRefundLedger(())
    ticket_id = _ticket(store)
    decide_refund(store, ledger, RECORDS, ticket_id=ticket_id, reviewer="Kim", decision="approve", amount_usd=80,
                  note="Approved for the removed seats", internal_note="Exception: long-time customer",
                  today=TODAY, now=T0, limit_usd=500.0)
    resolution = store.get(ticket_id).resolution
    assert resolution.note == "Approved for the removed seats"
    assert resolution.internal_note == "Exception: long-time customer"


# --- audit log -------------------------------------------------------------------

def test_audit_log_keeps_every_event_newest_first_including_denials():
    log = InMemoryAuditLog()
    log.record(at=T0, actor="Alex", role="agent", action="decide_refund", target="tk_1", allowed=False, detail="role")
    log.record(at=T0 + timedelta(seconds=1), actor="Kim", role="approver", action="decide_refund", target="tk_1")
    events = log.recent(10)
    assert [(e.actor, e.allowed) for e in events] == [("Kim", True), ("Alex", False)]
    assert events[1].as_dict()["detail"] == "role"

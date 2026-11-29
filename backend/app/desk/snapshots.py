"""JSON snapshots of a visitor's demo company and chats, so they survive a server restart (PLAN.md phase 3).

Pure functions: records in, plain JSON-able dicts out, and back. Only what carries between requests is kept;
per-turn agent fields (retrieved chunks, tool log, facts) are rebuilt every turn and never stored.
"""

from dataclasses import asdict
from datetime import date, datetime
from types import MappingProxyType
from typing import Any

from app.agent.llm import Classification
from app.agent.state import AgentState
from app.agent.transcripts import Entry, Transcript
from app.desk.audit import AuditEvent, InMemoryAuditLog
from app.tools.accounts import find_account
from app.tools.billing import Refund
from app.tools.stores import (
    DeskSettings, InMemoryOutbox, InMemoryRefundLedger, InMemoryTicketStore, Notice, Resolution, Ticket, TicketMessage,
    Workspace,
)

SESSION_FIELDS = ("session_id", "turn", "identity_failures", "last_email", "dispute_count", "last_was_refusal", "mode",
                  "open_ticket_id", "human_agent", "focus_charge_id", "verified_turn", "new_device")


def _dt(value: str | None) -> datetime | None:
    return datetime.fromisoformat(value) if value else None


# --- workspace -----------------------------------------------------------------

def _refund(r: Refund) -> dict[str, Any]:
    return {**asdict(r), "created_at": r.created_at.isoformat()}


def _ticket(t: Ticket) -> dict[str, Any]:
    return {**t.as_dict(), "issue_key": t.issue_key}


def _ticket_from(d: dict[str, Any]) -> Ticket:
    res = d.get("resolution")
    resolution = Resolution(decision=res["decision"], reviewer=res["reviewer"], note=res["note"],
                            decided_at=datetime.fromisoformat(res["decided_at"]), amount_usd=res["amount_usd"],
                            refund_id=res["refund_id"], internal_note=res.get("internal_note", "")) if res else None
    return Ticket(
        ticket_id=d["ticket_id"], user_id=d["user_id"], summary=d["summary"], reason=d["reason"],
        priority=d["priority"], issue_key=d["issue_key"], status=d["status"],
        created_at=datetime.fromisoformat(d["created_at"]), packet=MappingProxyType(dict(d["packet"])),
        team=d["team"], source=d["source"], resolution=resolution, owner=d.get("owner"),
        first_human_reply_at=_dt(d.get("first_human_reply_at")),
        messages=tuple(TicketMessage(kind=m["kind"], author=m["author"], text=m["text"],
                                     at=datetime.fromisoformat(m["at"])) for m in d.get("messages", ())),
        approval_requested_by=d.get("approval_requested_by"),
    )


def snapshot_workspace(ws: Workspace) -> dict[str, Any]:
    return {
        "refunds": [_refund(r) for r in ws.ledger.all()],
        "tickets": [_ticket(t) for t in ws.tickets.all()],
        "notices": [{**asdict(n), "created_at": n.created_at.isoformat()} for n in ws.outbox.all()],
        "audit": [e.as_dict() for e in reversed(ws.audit.recent(10_000))],  # oldest first
        "settings": {"ai_paused": ws.settings.ai_paused()},
    }


def restore_workspace(data: dict[str, Any]) -> Workspace:
    ledger = InMemoryRefundLedger(tuple(
        Refund(**{**r, "created_at": date.fromisoformat(r["created_at"])}) for r in data["refunds"]))
    tickets = InMemoryTicketStore()
    for t in data["tickets"]:
        tickets.save(_ticket_from(t))
    outbox = InMemoryOutbox()
    for n in data["notices"]:
        outbox.add(Notice(**{**n, "created_at": date.fromisoformat(n["created_at"])}))
    audit = InMemoryAuditLog()
    for e in data["audit"]:
        audit.record(at=datetime.fromisoformat(e["at"]), actor=e["actor"], role=e["role"], action=e["action"],
                     target=e["target"], allowed=e["allowed"], detail=e["detail"])
    return Workspace(ledger, tickets, outbox, audit,
                     DeskSettings(ai_paused=data.get("settings", {}).get("ai_paused", False)))


# --- chats ---------------------------------------------------------------------

def snapshot_session(state: AgentState) -> dict[str, Any]:
    return {
        **{f: getattr(state, f) for f in SESSION_FIELDS},
        "history": [list(h) for h in state.history],
        "account_id": state.account.user_id if state.account else None,
        "pending": state.pending.model_dump() if state.pending else None,
        "accounts_tried": list(state.accounts_tried),
    }


def restore_session(data: dict[str, Any]) -> AgentState:
    return AgentState(
        **{f: data[f] for f in SESSION_FIELDS},
        history=tuple(tuple(h) for h in data["history"]),
        account=find_account(data["account_id"]) if data["account_id"] else None,
        pending=Classification.model_validate(data["pending"]) if data["pending"] else None,
        accounts_tried=tuple(data["accounts_tried"]),
    )


def snapshot_transcript(t: Transcript) -> dict[str, Any]:
    return {"session_id": t.session_id, "workspace_id": t.workspace_id, "last_seq": t.last_seq,
            "updated_at": t.updated_at.isoformat(), "entries": [e.as_dict() for e in t.entries]}


def restore_transcript(data: dict[str, Any]) -> Transcript:
    entries = tuple(Entry(seq=e["seq"], role=e["role"], text=e["text"], at=datetime.fromisoformat(e["at"]),
                          author=e["author"]) for e in data["entries"])
    return Transcript(session_id=data["session_id"], workspace_id=data["workspace_id"], entries=entries,
                      last_seq=data["last_seq"], updated_at=datetime.fromisoformat(data["updated_at"]))

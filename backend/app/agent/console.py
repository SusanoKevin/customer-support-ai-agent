"""What people on the support team can see and do in Support Desk (log D40, D41, D47).

Reached only through the `/api/agent/*` routes, never by the model. Every call is scoped to one visitor's
demo company (`deps.workspace_id`) and made by an `Actor` whose role is checked in code; every action,
allowed or refused, goes to the audit log. Human decisions are the only path that writes a refund, and
the only text that may tell a customer an outcome, because a person made it.
"""

from dataclasses import dataclass, replace
from datetime import timedelta
from typing import Any, Literal

from app.agent import templates
from app.agent.deps import Deps
from app.agent.state import HISTORY_TURNS, AgentState
from app.desk.roles import APPROVAL_LIMITS_USD, Action, Role, can
from app.tools.accounts import Account, find_account
from app.tools.actions import add_ticket_message, assign_ticket, decide_refund, resolve_ticket
from app.tools.base import ToolResult
from app.tools.notifications import notify_account_holder
from app.tools.stores import Ticket

RECENT_CONVERSATIONS = 50
# Why someone who cannot decide refunds may still close a refund case (P23): never silently.
CLOSE_REASONS = frozenset({"customer_withdrew", "duplicate_case"})
# A taken-over chat with no word from its agent for this long goes back to the AI, so nobody is stranded (P18).
IDLE_HANDBACK = timedelta(minutes=10)
AUDIT_PAGE = 200
PRIORITY_ORDER = {"high": 0, "normal": 1, "low": 2}
CustomerRole = Literal["human_agent", "system"]


class ConsoleError(Exception):
    """A request the console cannot carry out. `status` is the HTTP status the route returns."""

    def __init__(self, status: int, reason: str, data: dict[str, Any] | None = None) -> None:
        super().__init__(reason)
        self.status = status
        self.reason = reason
        self.data = data or {}


@dataclass(frozen=True)
class Actor:
    """The person acting and the role they act in (chosen in the demo, from the CRM's sign-in in production)."""

    name: str
    role: Role


def _audit(deps: Deps, actor: Actor, action: str, target: str, allowed: bool = True, detail: str = "") -> None:
    deps.audit.record(at=deps.now(), actor=actor.name, role=actor.role, action=action, target=target,
                      allowed=allowed, detail=detail)


def _require(deps: Deps, actor: Actor, action: Action, target: str) -> None:
    if not can(actor.role, action):
        _audit(deps, actor, action, target, allowed=False, detail="role")
        raise ConsoleError(403, "not_allowed", {"role": actor.role, "action": action})


def _customer(account: Account | None) -> dict[str, Any] | None:
    if account is None:
        return None
    return {"user_id": account.user_id, "name": account.name, "email": account.email, "tier": account.tier,
            "contract_status": account.contract_status}


def _ticket_row(ticket: Ticket) -> dict[str, Any]:
    customer = _customer(find_account(ticket.user_id)) if ticket.user_id else None
    tier = customer["tier"] if customer else None
    due = ticket.created_at + timedelta(minutes=templates.response_minutes(tier, ticket.priority))
    return {**ticket.as_dict(), "customer": customer, "session_id": ticket.packet.get("session_id"),
            "response_target": templates.response_target(tier, ticket.priority), "response_due_at": due.isoformat()}


def list_tickets(deps: Deps) -> list[dict[str, Any]]:
    """Open first, then by priority, then the customer who has waited longest (P25)."""
    tickets = sorted(deps.tickets.all(), key=lambda t: t.created_at)
    tickets.sort(key=lambda t: (t.status != "open", PRIORITY_ORDER[t.priority]))
    return [_ticket_row(t) for t in tickets]


def locate(deps: Deps, ticket_id: str) -> Ticket:
    ticket = deps.tickets.get(ticket_id)
    if ticket is None:
        raise ConsoleError(404, "ticket_not_found")
    return ticket


def _owns(deps: Deps, session_id: str) -> bool:
    transcript = deps.transcripts.get(session_id)
    return transcript is not None and transcript.workspace_id == deps.workspace_id


def _session(deps: Deps, session_id: str) -> AgentState:
    """A chat in this visitor's company. Any other session reads as not found."""
    state = deps.sessions.get(session_id)
    if state is None or not _owns(deps, session_id):
        raise ConsoleError(404, "conversation_not_found")
    return state


def list_conversations(deps: Deps) -> list[dict[str, Any]]:
    rows = []
    for transcript in deps.transcripts.recent(RECENT_CONVERSATIONS * 20):
        if transcript.workspace_id != deps.workspace_id:
            continue
        hand_back_if_idle(deps, transcript.session_id)
        state = deps.sessions.get(transcript.session_id)
        last = transcript.entries[-1] if transcript.entries else None
        rows.append({
            "session_id": transcript.session_id, "updated_at": transcript.updated_at.isoformat(),
            "mode": state.mode if state else "bot", "human_agent": state.human_agent if state else None,
            "customer": _customer(state.account if state else None),
            "open_ticket_id": state.open_ticket_id if state else None,
            "last_message": last.text[:140] if last else "",
        })
    return rows[:RECENT_CONVERSATIONS]


def conversation(deps: Deps, session_id: str) -> dict[str, Any]:
    state = _session(deps, session_id)
    transcript = deps.transcripts.get(session_id)
    tickets = [t for t in deps.tickets.all() if t.packet.get("session_id") == session_id]
    return {
        "session_id": session_id, "mode": state.mode, "human_agent": state.human_agent,
        "account": _customer(state.account), "open_ticket_id": state.open_ticket_id,
        "entries": [e.as_dict() for e in transcript.entries] if transcript else [],
        "tickets": [_ticket_row(t) for t in sorted(tickets, key=lambda t: t.created_at)],
    }


def _post(deps: Deps, state: AgentState, role: CustomerRole, text: str, author: str | None = None,
          history_role: str | None = None) -> AgentState:
    """Adds a line the customer will see, and to the prompt history so the AI knows after a hand back."""
    deps.transcripts.append(state.session_id, deps.workspace_id, role, text, deps.now(), author=author)
    history = (*state.history, (history_role or "update", text))[-2 * HISTORY_TURNS:]
    return replace(state, history=history)


def _guard_owner(deps: Deps, actor: Actor, state: AgentState, action: str) -> None:
    if state.mode == "human" and state.human_agent and state.human_agent != actor.name:
        _audit(deps, actor, action, state.session_id, allowed=False, detail=f"taken_by {state.human_agent}")
        raise ConsoleError(409, "taken_by", {"human_agent": state.human_agent})


def take_over(deps: Deps, actor: Actor, session_id: str, force: bool = False) -> AgentState:
    _require(deps, actor, "take_over", session_id)
    state = _session(deps, session_id)
    previous = state.human_agent if state.mode == "human" else None
    if not force:
        _guard_owner(deps, actor, state, "take_over")
    state = replace(_post(deps, state, "system", templates.human_joined(actor.name)), mode="human",
                    human_agent=actor.name)
    deps.sessions.save(state)
    case = deps.tickets.get(state.open_ticket_id) if state.open_ticket_id else None
    if case is not None and case.owner is None:  # taking the chat takes its case (P25)
        assign_ticket(deps.tickets, ticket_id=case.ticket_id, owner=actor.name)
    _audit(deps, actor, "take_over", session_id, detail=f"from {previous}" if previous and previous != actor.name else "")
    return state


def send_message(deps: Deps, actor: Actor, session_id: str, text: str) -> AgentState:
    _require(deps, actor, "reply", session_id)
    state = _session(deps, session_id)
    if state.mode != "human":
        raise ConsoleError(409, "not_taken_over")
    _guard_owner(deps, actor, state, "reply")
    state = _post(deps, state, "human_agent", text.strip(), author=actor.name, history_role="human agent")
    deps.sessions.save(state)
    if state.open_ticket_id and deps.tickets.get(state.open_ticket_id):  # the reply counts on the case too (P25)
        add_ticket_message(deps.tickets, ticket_id=state.open_ticket_id, kind="reply", author=actor.name,
                           text=text, now=deps.now())
    _audit(deps, actor, "reply", session_id)
    return state


def _ticket_still_open(deps: Deps, ticket_id: str | None) -> bool:
    ticket = deps.tickets.get(ticket_id) if ticket_id else None
    return ticket is not None and ticket.status == "open"


def release(deps: Deps, actor: Actor, session_id: str) -> AgentState:
    _require(deps, actor, "take_over", session_id)
    state = _session(deps, session_id)
    if state.mode != "human":
        raise ConsoleError(409, "not_taken_over")
    still_open = _ticket_still_open(deps, state.open_ticket_id)
    state = replace(_post(deps, state, "system", templates.HANDED_BACK),
                    mode="awaiting_human" if still_open else "bot", human_agent=None,
                    open_ticket_id=state.open_ticket_id if still_open else None)
    deps.sessions.save(state)
    _audit(deps, actor, "hand_back", session_id)
    return state


def _invoice_id(ticket: Ticket) -> str:
    charge_id = ticket.packet.get("charge_id")
    charges = (ticket.packet.get("records_checked") or {}).get("charges", ())
    return next((c["invoice_id"] for c in charges if c["charge_id"] == charge_id), charge_id or "")


def _apply(deps: Deps, actor: Actor, ticket: Ticket, decision: str, amount_usd: float | None, note: str,
           internal_note: str) -> ToolResult:
    if decision == "resolve":
        return resolve_ticket(deps.tickets, ticket_id=ticket.ticket_id, reviewer=actor.name, note=note,
                              now=deps.now(), internal_note=internal_note)
    return decide_refund(deps.tickets, deps.ledger, deps.records, ticket_id=ticket.ticket_id, reviewer=actor.name,
                         decision=decision, amount_usd=amount_usd, note=note, today=deps.today(), now=deps.now(),
                         limit_usd=APPROVAL_LIMITS_USD[actor.role], internal_note=internal_note)


def _tell_account_holder(deps: Deps, ticket: Ticket, data: dict[str, Any], note: str) -> None:
    """Email on file. A failed notice never undoes a decision (same rule as B1)."""
    refund = data["refund"]
    kind = "refund_approved" if refund else "refund_denied"
    try:
        notify_account_holder(ticket.user_id, kind, refund["amount_usd"] if refund else 0.0, _invoice_id(ticket),
                              refund["refund_id"] if refund else ticket.ticket_id, deps.outbox, deps.today(),
                              note=note)
    except Exception:  # noqa: BLE001 - the outbox is a stand-in for an email provider; the decision stands
        return


def _is_refund_case(ticket: Ticket) -> bool:
    return ticket.user_id is not None and bool(ticket.packet.get("charge_id"))


def decide(deps: Deps, actor: Actor, ticket_id: str, decision: str, amount_usd: float | None, note: str,
           internal_note: str = "", close_reason: str | None = None) -> dict[str, Any]:
    ticket = locate(deps, ticket_id)
    _require(deps, actor, "resolve" if decision == "resolve" else "decide_refund", ticket_id)
    if (decision == "resolve" and _is_refund_case(ticket) and not can(actor.role, "decide_refund")
            and close_reason not in CLOSE_REASONS):
        _audit(deps, actor, "resolve", ticket_id, allowed=False, detail="needs_approver")
        raise ConsoleError(403, "needs_approver")
    if close_reason:
        internal_note = f"Closed: {close_reason.replace('_', ' ')}. {internal_note}".strip()
    result = _apply(deps, actor, ticket, decision, amount_usd, note, internal_note)
    if not result.ok:
        reason = result.data["reason"]
        _audit(deps, actor, decision, ticket_id, allowed=False, detail=reason)
        raise ConsoleError(403 if reason == "over_role_limit" else 409, reason, result.data)
    data = result.data
    _audit(deps, actor, decision, ticket_id,
           detail=f"${data['refund']['amount_usd']:.2f}" if data.get("refund") else "")
    if decision != "resolve" and ticket.user_id:
        _tell_account_holder(deps, ticket, data, note)

    session_id = ticket.packet.get("session_id")
    state = deps.sessions.get(session_id) if session_id and _owns(deps, session_id) else None
    if state is not None:
        text = templates.decision_update(ticket.ticket_id, ticket.team, decision, actor.name, note.strip(),
                                         data["refund"], _invoice_id(ticket))
        state = _post(deps, state, "system", text)
        if state.mode != "human" and state.open_ticket_id == ticket.ticket_id:
            state = replace(state, mode="bot", open_ticket_id=None)
        deps.sessions.save(state)
    elif decision == "resolve" and ticket.user_id:  # no chat (email or staff case): the closing note goes by email
        notify_account_holder(ticket.user_id, "case_reply", 0.0, "", ticket.ticket_id, deps.outbox, deps.today(),
                              note=note.strip())
    return data


def assign(deps: Deps, actor: Actor, ticket_id: str, owner: str | None) -> dict[str, Any]:
    locate(deps, ticket_id)
    _require(deps, actor, "assign", ticket_id)
    result = assign_ticket(deps.tickets, ticket_id=ticket_id, owner=owner)
    _audit(deps, actor, "assign", ticket_id, detail=result.data["owner"] or "unassigned")
    return result.data


def add_message(deps: Deps, actor: Actor, ticket_id: str, kind: str, text: str) -> dict[str, Any]:
    """A work note (staff only) or a comment the customer receives: in their chat if it is still there, else by
    email to the address on file. A comment with no way to reach the customer is refused, never dropped."""
    ticket = locate(deps, ticket_id)
    _require(deps, actor, "reply" if kind == "reply" else "note", ticket_id)
    delivered = "internal"
    if kind == "reply":
        session_id = ticket.packet.get("session_id")
        state = deps.sessions.get(session_id) if session_id and _owns(deps, session_id) else None
        if state is not None:
            deps.sessions.save(_post(deps, state, "human_agent", text.strip(), author=actor.name,
                                     history_role="human agent"))
            delivered = "chat"
        elif ticket.user_id:
            notify_account_holder(ticket.user_id, "case_reply", 0.0, "", ticket_id, deps.outbox, deps.today(),
                                  note=text.strip())
            delivered = "email"
        else:
            raise ConsoleError(409, "no_channel")
    add_ticket_message(deps.tickets, ticket_id=ticket_id, kind=kind, author=actor.name, text=text, now=deps.now())
    _audit(deps, actor, kind, ticket_id, detail=delivered)
    return {"ticket_id": ticket_id, "delivered_to": delivered}


def request_approval(deps: Deps, actor: Actor, ticket_id: str, note: str) -> dict[str, Any]:
    ticket = locate(deps, ticket_id)
    _require(deps, actor, "request_approval", ticket_id)
    if not _is_refund_case(ticket):
        raise ConsoleError(409, "not_a_refund_ticket")
    deps.tickets.save(replace(ticket, approval_requested_by=actor.name))
    add_ticket_message(deps.tickets, ticket_id=ticket_id, kind="note", author=actor.name,
                       text=f"Approval requested. {note.strip()}".strip(), now=deps.now())
    _audit(deps, actor, "request_approval", ticket_id)
    return {"ticket_id": ticket_id, "approval_requested_by": actor.name}


def settings(deps: Deps) -> dict[str, Any]:
    return {"ai_paused": deps.workspaces.stores_for(deps.workspace_id).settings.ai_paused()
            if deps.workspaces else deps.ai_paused}


def set_ai_paused(deps: Deps, actor: Actor, paused: bool) -> dict[str, Any]:
    _require(deps, actor, "pause_ai", "ai")
    if deps.workspaces is not None:
        deps.workspaces.stores_for(deps.workspace_id).settings.set_ai_paused(paused)
    _audit(deps, actor, "pause_ai", "ai", detail="paused" if paused else "resumed")
    return {"ai_paused": paused}


def audit_events(deps: Deps, actor: Actor) -> list[dict[str, Any]]:
    _require(deps, actor, "view_audit", "audit")
    return [e.as_dict() for e in deps.audit.recent(AUDIT_PAGE)]


def hand_back_if_idle(deps: Deps, session_id: str) -> bool:
    """Returns True if the chat's agent had gone quiet and the chat went back to the AI (P18)."""
    state = deps.sessions.get(session_id)
    transcript = deps.transcripts.get(session_id)
    if state is None or state.mode != "human" or transcript is None:
        return False
    last_agent = max((e.at for e in transcript.entries if e.role in ("human_agent", "system")), default=None)
    if last_agent is None or deps.now() - last_agent < IDLE_HANDBACK:
        return False
    scoped = deps.for_workspace(transcript.workspace_id)
    still_open = _ticket_still_open(scoped, state.open_ticket_id)
    state = replace(_post(scoped, state, "system", templates.HANDED_BACK),
                    mode="awaiting_human" if still_open else "bot", human_agent=None,
                    open_ticket_id=state.open_ticket_id if still_open else None)
    deps.sessions.save(state)
    scoped.audit.record(at=deps.now(), actor="system", role="system", action="idle_hand_back", target=session_id)
    return True


def updates(deps: Deps, session_id: str, after_seq: int) -> dict[str, Any]:
    """What the customer's widget polls for: human messages and decisions, never other sessions' data."""
    state = deps.sessions.get(session_id)
    entries = [e.as_dict() for e in deps.transcripts.since(session_id, after_seq)
               if e.role in ("human_agent", "system")]
    return {"mode": state.mode if state else "bot", "human_agent": state.human_agent if state else None,
            "entries": entries}


def in_human_mode(deps: Deps, session_id: str) -> bool:
    state = deps.sessions.get(session_id)
    return state is not None and state.mode == "human"

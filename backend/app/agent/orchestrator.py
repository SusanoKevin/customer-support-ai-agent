"""Agent state machine runner: one customer message in, a stream of events out.

Nodes live in `nodes.py`. This module loads the session, runs nodes until END, emits
status and trace events around each one, enforces the step limit, and saves the session.
"""

import time
from collections.abc import AsyncIterator, Awaitable, Callable
from dataclasses import replace

from app.agent import nodes, templates
from app.agent.deps import Deps
from app.agent.llm import LLMError, Usage
from app.agent.pricing import cost_usd
from app.agent.state import HISTORY_TURNS, STATUS_LABELS, AgentState, Node, finish_turn, start_turn
from app.events import DoneEvent, ErrorEvent, Event, StatusEvent, TraceEvent

NodeFn = Callable[[AgentState, Deps], Awaitable[nodes.Step]]

NODES: dict[Node, NodeFn] = {
    Node.CLASSIFY_INTENT: nodes.classify_intent,
    Node.VERIFY_ACCOUNT: nodes.verify_account_node,
    Node.RETRIEVE_POLICY: nodes.retrieve_policy_node,
    Node.DECIDE_ACTION: nodes.decide_action,
    Node.FILE_REFUND_REQUEST: nodes.file_refund_request_node,
    Node.ESCALATE: nodes.escalate_node,
    Node.RESPOND: nodes.respond,
}
# Escalating and responding always get to run, so a long turn still ends with a handoff.
ALWAYS_RUN = frozenset({Node.ESCALATE, Node.RESPOND})
HARD_STOP_EXTRA_STEPS = 3
COST_DECIMALS = 6


def _trace(node: Node, started: float, usage: tuple[Usage, ...] = ()) -> TraceEvent:
    """One drawer row per step. A step that retried a model call sums both calls."""
    models = sorted({u.model for u in usage})
    return TraceEvent(
        step=node, latency_ms=round((time.perf_counter() - started) * 1000, 1),
        model=", ".join(models) or None,
        tokens_in=sum(u.tokens_in for u in usage), tokens_out=sum(u.tokens_out for u in usage),
        cost_usd=round(sum(cost_usd(u) for u in usage), COST_DECIMALS),
    )


def _guard_steps(state: AgentState, max_steps: int) -> AgentState:
    if state.node == Node.END:
        return state
    if state.steps_taken >= max_steps + HARD_STOP_EXTRA_STEPS:
        return replace(state, node=Node.END, reply=state.reply or templates.MODEL_UNAVAILABLE)
    if state.steps_taken >= max_steps and state.node not in ALWAYS_RUN:
        return replace(state, node=Node.ESCALATE, escalation_reason="max_steps")
    return state


async def run_turn(session_id: str, message: str, deps: Deps, client_ip: str | None = None,
                   workspace_id: str | None = None) -> AsyncIterator[Event]:
    saved = deps.sessions.get(session_id) or AgentState(session_id=session_id)
    workspace = workspace_id or session_id
    deps.transcripts.append(session_id, workspace, "customer", message, deps.now())
    if saved.mode == "human":  # a human agent has the chat: the AI reads nothing and says nothing (log D41)
        history = (*saved.history, ("customer", message))[-2 * HISTORY_TURNS:]
        deps.sessions.save(replace(saved, history=history))
        yield DoneEvent(session_id=session_id)
        return

    state = start_turn(saved, message, client_ip)
    if deps.ai_paused:  # a team lead paused the AI: straight to a person, no model call (P21)
        ticket = deps.tickets.get(state.open_ticket_id) if state.open_ticket_id else None
        state = (replace(state, node=Node.RESPOND, reply=templates.awaiting_human(ticket.ticket_id))
                 if ticket is not None and ticket.status == "open"
                 else replace(state, node=Node.ESCALATE, escalation_reason="ai_paused"))
    while True:
        state = _guard_steps(state, deps.settings.agent_max_steps)
        if state.node == Node.END:
            break
        node = state.node
        label = STATUS_LABELS[node]
        yield StatusEvent(step=node, state="started", label=label)
        started = time.perf_counter()
        try:
            step = await NODES[node](state, deps)
        except LLMError as exc:
            yield StatusEvent(step=node, state="failed", label=label)
            yield _trace(node, started)
            yield ErrorEvent(code=exc.code, message="The assistant is temporarily unavailable", retryable=exc.retryable)
            state = replace(state, node=Node.RESPOND, reply=templates.MODEL_UNAVAILABLE,
                            steps_taken=state.steps_taken + 1)
            continue
        for event in step.events:
            yield event
        # A tool that failed for good fails its step, even though the node handled it (log B4).
        tool_failed = any(isinstance(e, ErrorEvent) and e.code == "tool_failed" for e in step.events)
        yield StatusEvent(step=node, state="failed" if tool_failed else "completed", label=label)
        yield _trace(node, started, step.usage)
        state = replace(step.state, steps_taken=step.state.steps_taken + 1)

    deps.sessions.save(finish_turn(state, state.reply or ""))
    deps.transcripts.append(session_id, workspace, "assistant", state.reply or "", deps.now())
    yield DoneEvent(session_id=session_id)

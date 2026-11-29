// Calls for Support Desk (/agent). Every request names the visitor's demo company and who is acting in which
// role; the backend checks the role on every route and audits it (backend/app/main.py desk_call, log D47).
import { API_BASE } from "./api";
import type { Mode } from "./conversation";
import { getWorkspaceId } from "./session";

export type Team = "billing" | "technical" | "account_security" | "general";
export type Role = "agent" | "approver" | "lead" | "admin";
export interface DeskUser { name: string; role: Role }
export type Decision = "approve" | "deny" | "resolve";
export type CloseReason = "customer_withdrew" | "duplicate_case";

export interface Customer { user_id: string; name: string; email: string; tier: string; contract_status: string }
export interface Resolution { decision: "approved" | "denied" | "resolved"; reviewer: string; note: string; decided_at: string; amount_usd: number | null; refund_id: string | null; internal_note: string }
export interface TicketMessage { kind: "reply" | "note"; author: string; text: string; at: string }
export interface Triage {
  verdict: "within_policy" | "needs_exception";
  rule: string | null;
  amount_usd: number;
  charge_id: string;
  limit_usd: number;
  refundable_remaining_usd: number;
  customer_reason: string;
}
export interface Ticket {
  ticket_id: string;
  user_id: string | null;
  summary: string;
  reason: string;
  priority: "low" | "normal" | "high";
  team: Team;
  source: "ai_agent" | "email" | "staff";
  owner: string | null;
  first_human_reply_at: string | null;
  messages: TicketMessage[];
  approval_requested_by: string | null;
  status: "open" | "resolved";
  created_at: string;
  packet: { triage?: Triage | null; charge_id?: string | null; records_checked?: Record<string, unknown>; agent_actions?: string[]; claim?: { message?: string }; [key: string]: unknown };
  resolution: Resolution | null;
  customer: Customer | null;
  session_id: string | null;
  response_target: string;
  response_due_at: string;
}
export interface Entry { seq: number; role: "customer" | "assistant" | "human_agent" | "system"; text: string; at: string; author: string | null }
export interface ConversationSummary { session_id: string; updated_at: string; mode: Mode; human_agent: string | null; customer: Customer | null; open_ticket_id: string | null; last_message: string }
export interface ConversationDetail { session_id: string; mode: Mode; human_agent: string | null; account: Customer | null; open_ticket_id: string | null; entries: Entry[]; tickets: Ticket[] }

export class AgentApiError extends Error {
  constructor(message: string, readonly status: number, readonly reason: string | null = null) {
    super(message);
  }
}

const REASONS: Record<string, string> = {
  over_remaining_amount: "That is more than is left to refund on this charge.",
  ticket_not_open: "This ticket is already resolved.",
  not_a_refund_ticket: "This ticket is not about a charge. Use Resolve instead.",
  not_taken_over: "Take over the chat first.",
  not_allowed: "Your role can't do that. Switch to a role that can.",
  needs_approver: "Only a billing approver or team lead can decide a refund. Request approval, or give a reason to close.",
  taken_by: "A colleague is already in this chat.",
  no_channel: "There's no way to reach this customer: no chat and no account email.",
  over_role_limit: "That's above your role's approval limit. A team lead can approve it.",
};

async function request<T>(user: DeskUser, path: string, init: RequestInit = {}): Promise<T> {
  let response: Response;
  try {
    response = await fetch(`${API_BASE}${path}`, {
      ...init,
      headers: {
        "content-type": "application/json", "x-workspace-id": getWorkspaceId(), "x-desk-role": user.role,
        "x-desk-name": user.name, ...init.headers,
      },
    });
  } catch {
    throw new AgentApiError("Could not reach the support service.", 0);
  }
  if (response.ok) return (await response.json()) as T;
  let detail: { message?: string; reason?: string } = {};
  try {
    detail = ((await response.json()) as { detail?: typeof detail }).detail ?? {};
  } catch {
    // Not JSON: use the status below.
  }
  const reason = detail.reason ?? null;
  const message = (reason && REASONS[reason]) ?? detail.message ?? `The console request failed (error ${response.status}).`;
  throw new AgentApiError(message, response.status, reason);
}

const post = (body: unknown): RequestInit => ({ method: "POST", body: JSON.stringify(body) });

export interface AuditEvent { at: string; actor: string; role: string; action: string; target: string; allowed: boolean; detail: string }

export const agentApi = {
  tickets: (user: DeskUser) => request<{ tickets: Ticket[] }>(user, "/api/agent/tickets").then((r) => r.tickets),
  conversations: (user: DeskUser) =>
    request<{ conversations: ConversationSummary[] }>(user, "/api/agent/conversations").then((r) => r.conversations),
  conversation: (user: DeskUser, sessionId: string) =>
    request<ConversationDetail>(user, `/api/agent/conversations/${encodeURIComponent(sessionId)}`),
  takeOver: (user: DeskUser, sessionId: string, force = false) =>
    request<{ mode: Mode }>(user, `/api/agent/conversations/${encodeURIComponent(sessionId)}/takeover`, post({ force })),
  send: (user: DeskUser, sessionId: string, text: string) =>
    request<{ mode: Mode }>(user, `/api/agent/conversations/${encodeURIComponent(sessionId)}/messages`, post({ text })),
  release: (user: DeskUser, sessionId: string) =>
    request<{ mode: Mode }>(user, `/api/agent/conversations/${encodeURIComponent(sessionId)}/release`, post({})),
  assign: (user: DeskUser, ticketId: string, owner: string | null) =>
    request<{ owner: string | null }>(user, `/api/agent/tickets/${encodeURIComponent(ticketId)}/assign`, post({ owner })),
  message: (user: DeskUser, ticketId: string, kind: "reply" | "note", text: string) =>
    request<{ delivered_to: "chat" | "email" | "internal" }>(user, `/api/agent/tickets/${encodeURIComponent(ticketId)}/messages`, post({ kind, text })),
  requestApproval: (user: DeskUser, ticketId: string, note: string) =>
    request<{ approval_requested_by: string }>(user, `/api/agent/tickets/${encodeURIComponent(ticketId)}/request-approval`, post({ note })),
  decide: (user: DeskUser, ticketId: string, body: { decision: Decision; amount_usd?: number; note: string; internal_note?: string; close_reason?: CloseReason }) =>
    request<{ ticket_id: string }>(user, `/api/agent/tickets/${encodeURIComponent(ticketId)}/decision`, post(body)),
  settings: (user: DeskUser) => request<{ ai_paused: boolean }>(user, "/api/agent/settings"),
  setAiPaused: (user: DeskUser, paused: boolean) => request<{ ai_paused: boolean }>(user, "/api/agent/settings", post({ ai_paused: paused })),
  audit: (user: DeskUser) => request<{ events: AuditEvent[] }>(user, "/api/agent/audit").then((r) => r.events),
};

// Pure helpers for the human agent console. Components only render what these return.
import type { Decision, DeskUser, Role, Team, Ticket } from "./agentApi";
import { humanize } from "./format";

export const TEAM_LABELS: Record<Team, string> = {
  billing: "Billing", technical: "Technical Support", account_security: "Account Security", general: "Support",
};

export type StatusFilter = "open" | "resolved";
export type TeamFilter = Team | "all";

export interface DecisionForm { reviewer: string; decision: Decision; amount: string; note: string }

export const ROLE_LABELS: Record<Role, string> = {
  agent: "Support agent", approver: "Billing approver", lead: "Team lead", admin: "Admin",
};
// Mirrors backend/app/desk/roles.py. The backend enforces it; the UI only hides what would be refused.
export const CAN_DECIDE_REFUNDS: Record<Role, boolean> = { agent: false, approver: true, lead: true, admin: false };
export const CAN_VIEW_AUDIT: Record<Role, boolean> = { agent: false, approver: false, lead: true, admin: true };
export const CAN_PAUSE_AI: Record<Role, boolean> = { agent: false, approver: false, lead: true, admin: true };
const ROLE_SET: ReadonlySet<string> = new Set(Object.keys(ROLE_LABELS));

export function filterTickets(tickets: readonly Ticket[], status: StatusFilter, team: TeamFilter): Ticket[] {
  return tickets.filter((t) => t.status === status && (team === "all" || t.team === team));
}

export function isRefundTicket(ticket: Ticket): boolean {
  return Boolean(ticket.packet.charge_id) && ticket.user_id !== null;
}

export interface ChargeRow { charge_id: string; invoice_id: string; amount_usd: number; billed_at: string; refundable_remaining_usd?: number }

/** The charge the ticket is about, from the records the AI checked. */
export function ticketCharge(ticket: Ticket): ChargeRow | null {
  const charges = ticket.packet.records_checked?.charges;
  if (!Array.isArray(charges) || !ticket.packet.charge_id) return null;
  return (charges as ChargeRow[]).find((c) => c.charge_id === ticket.packet.charge_id) ?? null;
}

/** What the customer asked for, or for a duplicate-charge ticket, what is left on that charge. */
export function defaultAmount(ticket: Ticket): string {
  const asked = ticket.packet.triage?.amount_usd;
  const left = ticketCharge(ticket)?.refundable_remaining_usd;
  const amount = typeof asked === "number" ? asked : left;
  return typeof amount === "number" ? amount.toFixed(2) : "";
}

/** The AI's triage note. It is advice for the human agent, never a decision (log D40). */
export function verdictLabel(ticket: Ticket): string | null {
  const triage = ticket.packet.triage;
  if (!triage) return null;
  return triage.verdict === "within_policy" ? "Within policy" : `Needs an exception: ${humanize(triage.rule ?? "policy").toLowerCase()}`;
}

/** Why the form cannot be sent, or null. The backend checks all of this again. */
export function decisionError(form: DecisionForm, ticket: Ticket): string | null {
  if (!form.reviewer.trim()) return "Enter your name so the customer knows who decided.";
  if (!form.note.trim()) return "Add a note for the customer. It is shown in the chat and the email.";
  const isRefund = isRefundTicket(ticket);
  if (form.decision === "resolve") return null;
  if (!isRefund) return "This ticket is not about a charge. Use Resolve.";
  if (form.decision === "deny") return null;
  const amount = Number(form.amount);
  if (!form.amount.trim() || !Number.isFinite(amount) || amount <= 0) return "Enter the amount to refund.";
  const remaining = ticket.packet.triage?.refundable_remaining_usd ?? ticketCharge(ticket)?.refundable_remaining_usd;
  if (typeof remaining === "number" && amount > remaining) return `Only $${remaining.toFixed(2)} is left to refund on this charge.`;
  return null;
}

const ROLE_KEY = "agent-console-role";
const NAME_KEY = "agent-console-name";

function load(key: string): string {
  try {
    return sessionStorage.getItem(key) ?? "";
  } catch {
    return "";
  }
}

function save(key: string, value: string): void {
  try {
    if (value) sessionStorage.setItem(key, value);
    else sessionStorage.removeItem(key);
  } catch {
    // Storage blocked: the sign-in lasts for this page view only.
  }
}

export type SignInState = DeskUser;

// Kept for this tab only, so closing it signs the agent out. An external store, like lib/session.ts,
// so components read it with useSyncExternalStore and the server render shows the sign-in form.
let signIn: SignInState | null | undefined;
const listeners = new Set<() => void>();

export function getSignIn(): SignInState | null {
  if (signIn === undefined) {
    const role = load(ROLE_KEY);
    const name = load(NAME_KEY);
    signIn = name && ROLE_SET.has(role) ? { name, role: role as Role } : null;
  }
  return signIn;
}

export function getServerSignIn(): SignInState | null {
  return null;
}

export function setSignIn(next: SignInState | null): void {
  save(ROLE_KEY, next?.role ?? "");
  save(NAME_KEY, next?.name ?? "");
  signIn = next;
  listeners.forEach((notify) => notify());
}

export function subscribeSignIn(listener: () => void): () => void {
  listeners.add(listener);
  return () => {
    listeners.delete(listener);
  };
}

const DATE_ONLY = /^\d{4}-\d{2}-\d{2}$/;

/** Ticket dates have no time of day, so they read as a day; transcript times read as an age. */
export function formatAge(iso: string, now: Date = new Date()): string {
  if (DATE_ONLY.test(iso)) {
    const today = `${now.getFullYear()}-${String(now.getMonth() + 1).padStart(2, "0")}-${String(now.getDate()).padStart(2, "0")}`;
    return iso === today ? "today" : iso;
  }
  const then = new Date(iso);
  if (Number.isNaN(then.getTime())) return iso;
  const minutes = Math.max(0, Math.round((now.getTime() - then.getTime()) / 60000));
  if (minutes < 1) return "just now";
  if (minutes < 60) return `${minutes} min ago`;
  const hours = Math.round(minutes / 60);
  return hours < 24 ? `${hours} h ago` : then.toLocaleDateString();
}

export type SlaLevel = "ok" | "warn" | "bad" | "met";
export interface SlaStatus { level: SlaLevel; label: string }
const WARN_AT = 0.7;
const BAD_AT = 0.9;

function span(ms: number): string {
  const minutes = Math.round(Math.abs(ms) / 60000);
  return `${Math.floor(minutes / 60)}h ${minutes % 60}m`;
}

/** Response goal countdown (P19), like ServiceNow's SLA percentage: amber at 70%, red at 90%, stops at the first reply. */
export function slaStatus(createdAt: string, dueAt: string, firstReplyAt: string | null, now: Date = new Date()): SlaStatus {
  const start = new Date(createdAt).getTime();
  const due = new Date(dueAt).getTime();
  if (firstReplyAt) {
    return new Date(firstReplyAt).getTime() <= due ? { level: "met", label: "Responded in time" } : { level: "bad", label: "Responded late" };
  }
  const left = due - now.getTime();
  if (left < 0) return { level: "bad", label: `Overdue by ${span(Math.min(left, -60000))}` }; // never "0h 0m"
  const used = (now.getTime() - start) / (due - start);
  return { level: used >= BAD_AT ? "bad" : used >= WARN_AT ? "warn" : "ok", label: `Respond in ${span(left)}` };
}

import type { Ticket } from "@/lib/agentApi";
import { slaStatus } from "@/lib/agentConsole";

const SLA_TONE = { ok: "bg-surface-2 text-muted", warn: "bg-warn/15 text-warn", bad: "bg-bad/15 text-bad", met: "bg-ok/15 text-ok" };

/** Response goal for an open case: time left, amber at 70%, red at 90% (P19). */
export function SlaTag({ ticket }: { ticket: Ticket }) {
  if (ticket.status !== "open" && !ticket.first_human_reply_at) return null;
  const sla = slaStatus(ticket.created_at, ticket.response_due_at, ticket.first_human_reply_at);
  return <span className={`rounded-full px-1.5 py-0.5 text-[10px] font-medium ${SLA_TONE[sla.level]}`}>{sla.label}</span>;
}

/** Marks a ticket the AI filed, so agents know no customer or colleague wrote it (log D41). */
export function AiTag() {
  return (
    <span title="Filed by the AI support agent" className="rounded-full bg-accent/15 px-1.5 py-0.5 text-[10px] font-semibold text-accent">
      AI agent
    </span>
  );
}

export function PriorityTag({ priority }: { priority: Ticket["priority"] }) {
  const tone = priority === "high" ? "bg-bad/15 text-bad" : "bg-surface-2 text-muted";
  return <span className={`rounded-full px-1.5 py-0.5 text-[10px] font-medium ${tone}`}>{priority}</span>;
}

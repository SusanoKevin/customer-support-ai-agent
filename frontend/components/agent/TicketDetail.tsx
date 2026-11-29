"use client";
import { useState, type FormEvent } from "react";
import { agentApi, type CloseReason, type Decision, type DeskUser, type Ticket } from "@/lib/agentApi";
import { CAN_DECIDE_REFUNDS, TEAM_LABELS, decisionError, defaultAmount, isRefundTicket, verdictLabel, type ChargeRow } from "@/lib/agentConsole";
import { humanize } from "@/lib/format";
import { CaseActivity } from "./CaseActivity";
import { AiTag, PriorityTag, SlaTag } from "./Tags";

interface TicketDetailProps {
  ticket: Ticket;
  user: DeskUser;
  onDecided: () => Promise<void>;
  onOpenConversation: (sessionId: string) => void;
}

export function TicketDetail({ ticket, user, onDecided, onOpenConversation }: TicketDetailProps) {
  const triage = ticket.packet.triage ?? null;
  const verdict = verdictLabel(ticket);
  const records = ticket.packet.records_checked ?? {};
  const charges = (Array.isArray(records.charges) ? records.charges : []) as ChargeRow[];
  const risk = records.risk as { signals?: string[]; score?: number; hold?: boolean } | undefined;
  const actions = ticket.packet.agent_actions ?? [];

  return (
    <div className="grid max-w-3xl gap-4">
      <section className="rounded-2xl border border-line bg-surface p-4">
        <div className="flex flex-wrap items-center gap-2">
          <h2 className="font-mono text-sm font-semibold">{ticket.ticket_id}</h2>
          {ticket.source === "ai_agent" ? <AiTag /> : <span className="rounded-full bg-surface-2 px-1.5 py-0.5 text-[10px]">via {ticket.source}</span>}
          <PriorityTag priority={ticket.priority} />
          <SlaTag ticket={ticket} />
          <span className="rounded-full bg-surface-2 px-1.5 py-0.5 text-[10px]">{TEAM_LABELS[ticket.team]}</span>
          <span className="rounded-full bg-surface-2 px-1.5 py-0.5 text-[10px]">{ticket.status}</span>
          {ticket.session_id && (
            <button onClick={() => onOpenConversation(ticket.session_id!)} className="ml-auto text-xs text-accent hover:underline">
              Open the AI conversation
            </button>
          )}
        </div>
        <p className="mt-2 text-sm">{ticket.summary}</p>
        <dl className="mt-3 grid grid-cols-[auto_1fr] gap-x-4 gap-y-1 text-xs">
          <dt className="text-muted">Customer</dt>
          <dd>{ticket.customer ? `${ticket.customer.name} (${ticket.customer.email}) · ${ticket.customer.tier} · contract ${ticket.customer.contract_status}` : "Not verified"}</dd>
          <dt className="text-muted">Reason</dt>
          <dd>{humanize(ticket.reason)}</dd>
          <dt className="text-muted">Response goal</dt>
          <dd>{ticket.response_target}</dd>
          <dt className="text-muted">Filed</dt>
          <dd>{new Date(ticket.created_at).toLocaleString()} {ticket.source === "ai_agent" ? "by the AI support agent" : `via ${ticket.source}`}</dd>
          <dt className="text-muted">Owner</dt>
          <dd>{ticket.owner ?? "Unassigned"}</dd>
        </dl>
      </section>

      {triage && (
        <section className={`rounded-2xl border p-4 ${triage.verdict === "within_policy" ? "border-ok/40 bg-ok/5" : "border-warn/40 bg-warn/5"}`}>
          <h3 className="text-xs font-semibold">AI triage note (advice only, the decision is yours)</h3>
          <p className="mt-1 text-sm font-medium">{verdict}</p>
          <p className="mt-1 text-xs text-muted">
            Asked for ${triage.amount_usd.toFixed(2)} on {triage.charge_id}. Tier limit ${triage.limit_usd.toFixed(2)} per charge,
            ${triage.refundable_remaining_usd.toFixed(2)} left to refund on this charge.
          </p>
          <p className="mt-2 text-xs"><span className="text-muted">In the customer&apos;s words:</span> {triage.customer_reason}</p>
        </section>
      )}

      {(charges.length > 0 || risk) && (
        <section className="rounded-2xl border border-line bg-surface p-4 text-xs">
          <h3 className="font-semibold">Records the AI checked</h3>
          {charges.length > 0 && (
            <table className="mt-2 w-full text-left">
              <thead className="text-muted"><tr><th className="py-1 font-medium">Invoice</th><th className="font-medium">Billed</th><th className="font-medium">Amount</th><th className="font-medium">Left to refund</th></tr></thead>
              <tbody>
                {charges.map((c) => (
                  <tr key={c.charge_id} className={c.charge_id === ticket.packet.charge_id ? "font-semibold" : ""}>
                    <td className="py-0.5 font-mono">{c.invoice_id}{c.charge_id === ticket.packet.charge_id && <span className="ml-1 font-sans text-accent">(this ticket)</span>}</td><td>{c.billed_at}</td><td>${c.amount_usd.toFixed(2)}</td>
                    <td>{typeof c.refundable_remaining_usd === "number" ? `$${c.refundable_remaining_usd.toFixed(2)}` : "-"}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
          {risk && (
            <p className="mt-2">
              <span className="text-muted">Impostor signals:</span> {risk.signals?.length ? risk.signals.map(humanize).join(", ") : "none"}
              {risk.hold ? " (held for review)" : ""}
            </p>
          )}
        </section>
      )}

      {actions.length > 0 && (
        <details className="rounded-2xl border border-line bg-surface p-4 text-xs">
          <summary className="cursor-pointer font-semibold">What the AI did ({actions.length} steps)</summary>
          <ol className="mt-2 list-decimal space-y-0.5 pl-5 font-mono text-[11px] text-muted">
            {actions.map((a, i) => <li key={i}>{a}</li>)}
          </ol>
        </details>
      )}

      <CaseActivity ticket={ticket} user={user} onChanged={onDecided} />

      {ticket.resolution ? (
        <section className="rounded-2xl border border-line bg-surface p-4 text-xs">
          <h3 className="font-semibold">Decision</h3>
          <p className="mt-1">
            {humanize(ticket.resolution.decision)} by {ticket.resolution.reviewer}
            {ticket.resolution.amount_usd !== null && ` · $${ticket.resolution.amount_usd.toFixed(2)} (refund ${ticket.resolution.refund_id})`}
          </p>
          <p className="mt-1 text-muted">Note to the customer: {ticket.resolution.note}</p>
          {ticket.resolution.internal_note && <p className="mt-1 text-muted">Internal note: {ticket.resolution.internal_note}</p>}
        </section>
      ) : (
        <DecisionForm ticket={ticket} user={user} onDecided={onDecided} />
      )}
    </div>
  );
}

function DecisionForm({ ticket, user, onDecided }: Omit<TicketDetailProps, "onOpenConversation">) {
  const isRefund = isRefundTicket(ticket) && CAN_DECIDE_REFUNDS[user.role];
  const [decision, setDecision] = useState<Decision>(isRefund ? "approve" : "resolve");
  const [amount, setAmount] = useState(defaultAmount(ticket));
  const [note, setNote] = useState("");
  const [internalNote, setInternalNote] = useState("");
  const mustGiveReason = isRefundTicket(ticket) && !CAN_DECIDE_REFUNDS[user.role];
  const [closeReason, setCloseReason] = useState<CloseReason>("customer_withdrew");
  const [error, setError] = useState<string | null>(null);
  const [isBusy, setIsBusy] = useState(false);

  async function submit(e: FormEvent) {
    e.preventDefault();
    const form = { reviewer: user.name, decision, amount, note };
    const problem = decisionError(form, ticket);
    if (problem) return setError(problem);
    setIsBusy(true);
    setError(null);
    try {
      await agentApi.decide(user, ticket.ticket_id, {
        decision, note: note.trim(), internal_note: internalNote.trim(), ...(decision === "approve" ? { amount_usd: Number(amount) } : {}),
        ...(mustGiveReason ? { close_reason: closeReason } : {}),
      });
      await onDecided();
    } catch (err: unknown) {
      setError(err instanceof Error ? err.message : "The decision was not saved.");
    } finally {
      setIsBusy(false);
    }
  }

  const options: { value: Decision; label: string }[] = isRefund
    ? [{ value: "approve", label: "Approve refund" }, { value: "deny", label: "Deny" }, { value: "resolve", label: "Close without a refund decision" }]
    : [{ value: "resolve", label: "Resolve" }];

  return (
    <form onSubmit={submit} className="rounded-2xl border border-line bg-surface p-4 text-xs">
      <h3 className="font-semibold">Your decision</h3>
      <fieldset className="mt-2 flex flex-wrap gap-3">
        <legend className="sr-only">Decision</legend>
        {options.map((o) => (
          <label key={o.value} className="flex items-center gap-1.5">
            <input type="radio" name="decision" value={o.value} checked={decision === o.value} onChange={() => setDecision(o.value)} />
            {o.label}
          </label>
        ))}
      </fieldset>
      {decision === "approve" && (
        <label className="mt-3 block">
          <span className="font-medium">Amount to refund (USD). Lower it for a partial refund.</span>
          <input type="number" min="0.01" step="0.01" value={amount} onChange={(e) => setAmount(e.target.value)}
            className="mt-1 w-40 rounded-lg border border-line bg-surface-2 px-2 py-1.5 text-sm outline-none focus:border-accent" />
        </label>
      )}
      <label className="mt-3 block">
        <span className="font-medium">Note to the customer (sent to their chat, or emailed if they have an account)</span>
        <textarea value={note} maxLength={1000} rows={3} onChange={(e) => setNote(e.target.value)}
          className="mt-1 w-full rounded-lg border border-line bg-surface-2 px-2 py-1.5 text-sm outline-none focus:border-accent" />
      </label>
      <label className="mt-3 block">
        <span className="font-medium">Internal note (staff and finance only, never shown to the customer)</span>
        <textarea value={internalNote} maxLength={1000} rows={2} onChange={(e) => setInternalNote(e.target.value)}
          className="mt-1 w-full rounded-lg border border-line bg-surface-2 px-2 py-1.5 text-sm outline-none focus:border-accent" />
      </label>
      {mustGiveReason && (
        <label className="mt-3 block">
          <span className="font-medium">Your role can&apos;t decide this refund. To close the case anyway, give a reason (or use Request approval above).</span>
          <select value={closeReason} onChange={(e) => setCloseReason(e.target.value as CloseReason)}
            className="mt-1 block rounded-lg border border-line bg-surface-2 px-2 py-1.5">
            <option value="customer_withdrew">The customer withdrew the request</option>
            <option value="duplicate_case">Duplicate of another case</option>
          </select>
        </label>
      )}
      {error && <p role="alert" className="mt-2 text-bad">{error}</p>}
      <button type="submit" disabled={isBusy} className="mt-3 rounded-lg bg-accent px-3 py-2 text-sm font-medium text-on-accent disabled:opacity-40">
        {isBusy ? "Saving..." : "Submit decision"}
      </button>
    </form>
  );
}

"use client";
import { useState, type FormEvent } from "react";
import { agentApi, type DeskUser, type Ticket } from "@/lib/agentApi";
import { CAN_DECIDE_REFUNDS, isRefundTicket } from "@/lib/agentConsole";
import { clearDraft, getDraft, setDraft } from "@/lib/drafts";

interface Props {
  ticket: Ticket;
  user: DeskUser;
  onChanged: () => Promise<void>;
}

type Kind = "reply" | "note";
const DELIVERED: Record<string, string> = { chat: "Sent to the customer's chat.", email: "Emailed to the customer.", internal: "Work note saved." };

/** ServiceNow-style case work: assign, request approval, and one composer for additional comments and work notes. */
export function CaseActivity({ ticket, user, onChanged }: Props) {
  const draftKey = `case:${ticket.ticket_id}`;
  const [kind, setKind] = useState<Kind>("note");
  const [text, setText] = useState(() => getDraft(draftKey));
  const [status, setStatus] = useState<string | null>(null);
  const [isBusy, setIsBusy] = useState(false);
  const isOpen = ticket.status === "open";
  const canAskApproval = isOpen && isRefundTicket(ticket) && !CAN_DECIDE_REFUNDS[user.role] && !ticket.approval_requested_by;

  async function run(action: () => Promise<unknown>, done: string) {
    setIsBusy(true);
    setStatus(null);
    try {
      await action();
      setStatus(done);
      await onChanged();
      return true;
    } catch (e: unknown) {
      setStatus(e instanceof Error ? e.message : "That did not work.");
      return false;
    } finally {
      setIsBusy(false);
    }
  }

  async function post(e: FormEvent) {
    e.preventDefault();
    const body = text.trim();
    if (!body) return;
    let delivered = "internal";
    const ok = await run(async () => { delivered = (await agentApi.message(user, ticket.ticket_id, kind, body)).delivered_to; }, "");
    if (ok) {
      setStatus(DELIVERED[delivered]);
      setText("");
      clearDraft(draftKey);
    }
  }

  return (
    <section className="rounded-2xl border border-line bg-surface p-4 text-xs">
      <div className="flex flex-wrap items-center gap-2">
        <h3 className="font-semibold">Activity</h3>
        <span className="text-muted">Assigned to {ticket.owner ?? "nobody"}</span>
        {ticket.approval_requested_by && <span className="rounded-full bg-warn/15 px-1.5 py-0.5 text-[10px] text-warn">Approval requested by {ticket.approval_requested_by}</span>}
        <div className="ml-auto flex gap-2">
          {isOpen && ticket.owner !== user.name && (
            <button disabled={isBusy} onClick={() => run(() => agentApi.assign(user, ticket.ticket_id, user.name), "Assigned to you.")}
              className="rounded-md border border-line px-2 py-1 hover:border-accent disabled:opacity-40">Assign to me</button>
          )}
          {isOpen && ticket.owner && (
            <button disabled={isBusy} onClick={() => run(() => agentApi.assign(user, ticket.ticket_id, null), "Unassigned.")}
              className="rounded-md border border-line px-2 py-1 hover:border-accent disabled:opacity-40">Unassign</button>
          )}
          {canAskApproval && (
            <button disabled={isBusy} onClick={() => run(() => agentApi.requestApproval(user, ticket.ticket_id, text.trim()), "Approval requested.")}
              className="rounded-md bg-accent px-2 py-1 font-medium text-on-accent disabled:opacity-40">Request approval</button>
          )}
        </div>
      </div>

      {ticket.messages.length > 0 && (
        <ol className="mt-3 space-y-2">
          {ticket.messages.map((m, i) => (
            <li key={i} className={`rounded-lg px-3 py-2 ${m.kind === "note" ? "bg-warn/10" : "bg-surface-2"}`}>
              <p className="text-[10px] text-muted">{m.kind === "note" ? "Work note" : "Additional comment"} · {m.author} · {new Date(m.at).toLocaleString()}</p>
              <p className="mt-0.5 whitespace-pre-wrap">{m.text}</p>
            </li>
          ))}
        </ol>
      )}

      {isOpen && (
        <form onSubmit={post} className="mt-3">
          <div role="tablist" aria-label="Message type" className="flex gap-1">
            {(["note", "reply"] as Kind[]).map((k) => (
              <button key={k} type="button" role="tab" aria-selected={kind === k} onClick={() => setKind(k)}
                className={`rounded-md px-2 py-1 ${kind === k ? "bg-surface-2 font-medium" : "text-muted"}`}>
                {k === "note" ? "Work note (staff only)" : "Additional comment (customer sees it)"}
              </button>
            ))}
          </div>
          <label htmlFor={`compose-${ticket.ticket_id}`} className="sr-only">Message</label>
          <textarea id={`compose-${ticket.ticket_id}`} rows={3} maxLength={2000} value={text}
            onChange={(e) => { setText(e.target.value); setDraft(draftKey, e.target.value); }}
            className={`mt-1 w-full rounded-lg border px-2 py-1.5 text-sm outline-none focus:border-accent ${kind === "note" ? "border-warn/40 bg-warn/5" : "border-line bg-surface-2"}`} />
          <div className="mt-1 flex items-center gap-2">
            <button type="submit" disabled={isBusy || !text.trim()} className="rounded-lg bg-accent px-3 py-1.5 font-medium text-on-accent disabled:opacity-40">
              {kind === "note" ? "Save work note" : "Send to customer"}
            </button>
            {status && <span role="status" className="text-muted">{status}</span>}
          </div>
        </form>
      )}
    </section>
  );
}

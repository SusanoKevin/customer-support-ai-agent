"use client";
import { useCallback, useEffect, useRef, useState, type FormEvent } from "react";
import { agentApi, type ConversationDetail, type ConversationSummary, type DeskUser, type Entry } from "@/lib/agentApi";
import { formatAge } from "@/lib/agentConsole";
import { stripCitations } from "@/lib/citations";
import { clearDraft, getDraft, setDraft } from "@/lib/drafts";
import { createLatestGuard } from "@/lib/latest";

const DETAIL_POLL_MS = 2000;
const MODE_LABELS = { bot: "AI is handling", awaiting_human: "Waiting for a person", human: "A person has taken over" } as const;

interface ListProps {
  conversations: ConversationSummary[];
  selectedId: string | null;
  onSelect: (id: string) => void;
}

export function ConversationList({ conversations, selectedId, onSelect }: ListProps) {
  if (conversations.length === 0) return <p className="p-4 text-xs text-muted">No conversations yet.</p>;
  return (
    <ul className="max-h-[70dvh] overflow-y-auto md:max-h-none">
      {conversations.map((c) => (
        <li key={c.session_id}>
          <button onClick={() => onSelect(c.session_id)} aria-current={c.session_id === selectedId}
            className={`w-full border-b border-line px-3 py-2.5 text-left hover:bg-surface-2 ${c.session_id === selectedId ? "bg-surface-2" : ""}`}>
            <div className="flex items-center gap-2 text-[11px]">
              <span className="font-medium">{c.customer ? c.customer.name : "Unverified visitor"}</span>
              <span className={c.mode === "bot" ? "text-muted" : "text-warn"}>{MODE_LABELS[c.mode]}</span>
              <span className="ml-auto text-muted">{formatAge(c.updated_at)}</span>
            </div>
            <p className="mt-1 line-clamp-2 text-xs text-muted">{c.last_message}</p>
          </button>
        </li>
      ))}
    </ul>
  );
}

interface ViewProps {
  sessionId: string;
  user: DeskUser;
  onChanged: () => Promise<void>;
  onOpenTicket: (ticketId: string) => void;
}

/** The whole chat as the customer saw it, with an override: while taken over the AI says nothing (log D41). */
export function ConversationView({ sessionId, user, onChanged, onOpenTicket }: ViewProps) {
  const [detail, setDetail] = useState<ConversationDetail | null>(null);
  // The draft survives switching tab or chat and a failed send; only a successful send clears it (log F20).
  const [reply, setReplyState] = useState(() => getDraft(sessionId));
  const [error, setError] = useState<string | null>(null);
  const [isBusy, setIsBusy] = useState(false);
  const [guard] = useState(createLatestGuard);
  const endRef = useRef<HTMLDivElement>(null);

  function setReply(text: string) {
    setReplyState(text);
    setDraft(sessionId, text);
  }

  const load = useCallback(async () => {
    const request = guard.next();
    try {
      const data = await agentApi.conversation(user, sessionId);
      if (guard.accept(request)) setDetail(data); // an older poll must not undo a newer state
    } catch (e: unknown) {
      setError(e instanceof Error ? e.message : "The conversation could not load.");
    }
  }, [user, sessionId, guard]);

  useEffect(() => {
    const first = setTimeout(() => void load(), 0); // from a timer, so the effect itself never sets state
    const timer = setInterval(() => void load(), DETAIL_POLL_MS);
    return () => {
      clearTimeout(first);
      clearInterval(timer);
    };
  }, [load]);

  const entryCount = detail?.entries.length ?? 0;
  useEffect(() => {
    endRef.current?.scrollIntoView({ block: "end" });
  }, [entryCount]);

  /** Runs one action. Buttons come back as soon as this chat reloads; the side lists refresh in the background. */
  async function act(action: () => Promise<unknown>): Promise<boolean> {
    setIsBusy(true);
    setError(null);
    try {
      await action();
      await load();
      void onChanged();
      return true;
    } catch (e: unknown) {
      setError(e instanceof Error ? e.message : "That did not work.");
      return false;
    } finally {
      setIsBusy(false);
    }
  }

  async function send(e: FormEvent) {
    e.preventDefault();
    const text = reply.trim();
    if (!text) return;
    if (await act(() => agentApi.send(user, sessionId, text))) {
      setReplyState("");
      clearDraft(sessionId);
    }
  }

  if (!detail) return <p className="text-sm text-muted">{error ?? "Loading conversation..."}</p>;
  const isTakenOver = detail.mode === "human";
  // A colleague has this chat: say who, and only take it from them on purpose (P18).
  const colleague = isTakenOver && detail.human_agent && detail.human_agent !== user.name ? detail.human_agent : null;
  const isMine = isTakenOver && !colleague;

  return (
    <div className="flex max-w-3xl flex-col gap-3">
      <section className="flex flex-wrap items-center gap-2 rounded-2xl border border-line bg-surface p-3 text-xs">
        <div>
          <p className="font-semibold">{detail.account ? `${detail.account.name} (${detail.account.email}) · ${detail.account.tier}` : "Unverified visitor"}</p>
          <p className="text-muted">
            {MODE_LABELS[detail.mode]}{detail.human_agent ? ` · ${detail.human_agent}` : ""} · session <span className="font-mono">{sessionId}</span>
          </p>
        </div>
        <div className="ml-auto flex flex-wrap gap-2">
          {detail.tickets.map((t) => (
            <button key={t.ticket_id} onClick={() => onOpenTicket(t.ticket_id)} className="rounded-md border border-line px-2 py-1 font-mono hover:border-accent">
              {t.ticket_id} ({t.status})
            </button>
          ))}
          {colleague ? (
            <button disabled={isBusy} onClick={() => act(() => agentApi.takeOver(user, sessionId, true))}
              className="rounded-md border border-warn px-3 py-1 font-medium text-warn hover:opacity-90 disabled:opacity-40">
              Take it from {colleague}
            </button>
          ) : isMine ? (
            <button disabled={isBusy} onClick={() => act(() => agentApi.release(user, sessionId))}
              className="rounded-md border border-line px-3 py-1 font-medium hover:border-accent disabled:opacity-40">
              Hand back to the AI
            </button>
          ) : (
            <button disabled={isBusy} onClick={() => act(() => agentApi.takeOver(user, sessionId))}
              className="rounded-md bg-warn px-3 py-1 font-medium text-white hover:opacity-90 disabled:opacity-40">
              Take over from the AI
            </button>
          )}
        </div>
      </section>
      {error && <p role="alert" className="text-xs text-bad">{error}</p>}

      <section aria-label="Transcript" className="flex max-h-[60dvh] flex-col gap-2 overflow-y-auto rounded-2xl border border-line bg-surface p-3">
        {detail.entries.length === 0 && <p className="text-xs text-muted">Nothing said yet.</p>}
        {detail.entries.map((e) => <TranscriptEntry key={e.seq} entry={e} />)}
        <div ref={endRef} />
      </section>

      {colleague ? (
        <p className="text-xs text-warn">{colleague} is in this chat. Only take it if they asked you to; the customer will see you join.</p>
      ) : isMine ? (
        <form onSubmit={send} className="flex gap-2">
          <label htmlFor="agent-reply" className="sr-only">Reply to the customer</label>
          <textarea id="agent-reply" rows={2} value={reply} maxLength={2000} onChange={(e) => setReply(e.target.value)}
            placeholder={`Reply as ${user.name}...`}
            className="flex-1 resize-none rounded-xl border border-line bg-surface px-3 py-2 text-sm outline-none focus:border-accent" />
          <button type="submit" disabled={isBusy || !reply.trim()} className="rounded-xl bg-accent px-4 text-sm font-medium text-on-accent disabled:opacity-40">
            Send
          </button>
        </form>
      ) : (
        <p className="text-xs text-muted">Take over to reply. The AI stops answering until you hand the chat back.</p>
      )}
    </div>
  );
}

const ROLE_STYLES: Record<Entry["role"], { label: string; className: string }> = {
  customer: { label: "Customer", className: "self-end bg-accent text-on-accent" },
  assistant: { label: "AI agent", className: "bg-surface-2" },
  human_agent: { label: "Support team", className: "border border-ok/40 bg-ok/10" },
  system: { label: "System", className: "self-center bg-transparent text-center text-muted" },
};

function TranscriptEntry({ entry }: { entry: Entry }) {
  const style = ROLE_STYLES[entry.role];
  const label = entry.role === "human_agent" && entry.author ? `${entry.author} (support team)` : style.label;
  const isRight = entry.role === "customer";
  return (
    <div className={`flex max-w-[85%] flex-col gap-0.5 ${isRight ? "self-end items-end" : entry.role === "system" ? "self-center" : ""}`}>
      <span className="text-[10px] text-muted">{label} · {new Date(entry.at).toLocaleTimeString()}</span>
      <p className={`whitespace-pre-wrap rounded-xl px-3 py-1.5 text-xs leading-relaxed ${style.className}`}>{(entry.role === "assistant" ? stripCitations(entry.text) : entry.text) || "(no reply)"}</p>
    </div>
  );
}

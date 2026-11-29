"use client";
import { useCallback, useEffect, useState, useSyncExternalStore } from "react";
import { agentApi, type ConversationSummary, type Ticket } from "@/lib/agentApi";
import { AuditView } from "./AuditView";
import { CAN_PAUSE_AI, CAN_VIEW_AUDIT, ROLE_LABELS, getServerSignIn, getSignIn, setSignIn, subscribeSignIn } from "@/lib/agentConsole";
import { ConversationList, ConversationView } from "./ConversationView";
import { SignIn } from "./SignIn";
import { TicketDetail } from "./TicketDetail";
import { TicketList } from "./TicketList";

type Tab = "tickets" | "conversations" | "audit";
const LIST_POLL_MS = 5000;

/** The human agent's tab in the CRM: tickets the AI filed, and the AI's chats with an override (log D41). */
export function AgentConsole() {
  const signIn = useSyncExternalStore(subscribeSignIn, getSignIn, getServerSignIn);
  const [tab, setTab] = useState<Tab>("tickets");
  const [tickets, setTickets] = useState<Ticket[]>([]);
  const [conversations, setConversations] = useState<ConversationSummary[]>([]);
  const [selectedTicket, setSelectedTicket] = useState<string | null>(null);
  const [selectedSession, setSelectedSession] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [aiPaused, setAiPaused] = useState(false);

  const signOut = useCallback((message: string | null = null) => {
    setSignIn(null);
    setError(message);
  }, []);

  const refresh = useCallback(async () => {
    if (!signIn) return;
    try {
      const [t, c] = await Promise.all([agentApi.tickets(signIn), agentApi.conversations(signIn)]);
      setTickets(t);
      setConversations(c);
      setAiPaused((await agentApi.settings(signIn)).ai_paused);
      setError(null);
    } catch (e: unknown) {
      setError(e instanceof Error ? e.message : "The console could not load.");
    }
  }, [signIn]);

  useEffect(() => {
    if (!signIn) return;
    const first = setTimeout(() => void refresh(), 0); // from a timer, so the effect itself never sets state
    const timer = setInterval(() => void refresh(), LIST_POLL_MS);
    return () => {
      clearTimeout(first);
      clearInterval(timer);
    };
  }, [signIn, refresh]);

  if (!signIn) {
    return (
      <SignIn
        error={error}
        onSignIn={async (name, role) => {
          try {
            await agentApi.tickets({ name, role });
            setSignIn({ name, role });
            setError(null);
          } catch (e: unknown) {
            setError(e instanceof Error ? e.message : "The desk could not open.");
          }
        }}
      />
    );
  }

  const ticket = tickets.find((t) => t.ticket_id === selectedTicket) ?? null;
  const openConversation = (sessionId: string) => {
    setSelectedSession(sessionId);
    setTab("conversations");
  };
  const openCount = tickets.filter((t) => t.status === "open").length;
  const liveCount = conversations.filter((c) => c.mode !== "bot").length;

  return (
    <div className="flex min-h-dvh flex-col">
      <header className="flex flex-wrap items-center gap-3 border-b border-line bg-surface px-4 py-3">
        <span className="flex size-7 items-center justify-center rounded-md bg-accent text-xs font-bold text-on-accent">S</span>
        <div>
          <h1 className="text-sm font-semibold">Support Desk</h1>
          <p className="text-[11px] text-muted">Every ticket, email, staff or AI agent, and the chats the AI is handling. Only people decide refunds.</p>
        </div>
        <div role="tablist" aria-label="Console views" className="ml-auto flex gap-1 rounded-lg bg-surface-2 p-1 text-xs">
          <TabButton isActive={tab === "tickets"} onClick={() => setTab("tickets")}>Tickets ({openCount} open)</TabButton>
          <TabButton isActive={tab === "conversations"} onClick={() => setTab("conversations")}>AI conversations ({liveCount} need a person)</TabButton>
        </div>
        {CAN_VIEW_AUDIT[signIn.role] && <TabButton isActive={tab === "audit"} onClick={() => setTab("audit")}>Audit log</TabButton>}
        {aiPaused && <span className="rounded-full bg-warn/15 px-2 py-0.5 text-[11px] font-medium text-warn">AI paused: every chat goes to a person</span>}
        {CAN_PAUSE_AI[signIn.role] && (
          <button onClick={async () => { setAiPaused((await agentApi.setAiPaused(signIn, !aiPaused)).ai_paused); }}
            className="rounded-md border border-line px-2 py-1 text-xs hover:border-accent">{aiPaused ? "Resume AI" : "Pause AI"}</button>
        )}
        <span className="text-xs text-muted">{signIn.name} · {ROLE_LABELS[signIn.role]}</span>
        <button onClick={() => signOut()} className="rounded-md border border-line px-2 py-1 text-xs hover:border-accent">Switch role</button>
      </header>
      {error && <p role="alert" className="border-b border-bad/40 bg-bad/10 px-4 py-2 text-xs">{error}</p>}

      {tab === "audit" ? <main className="p-4"><AuditView user={signIn} /></main> : (
      <div className="grid min-h-0 flex-1 grid-rows-[auto_1fr] md:grid-cols-[340px_1fr] md:grid-rows-1">
        <aside className="min-h-0 border-b border-line bg-surface md:border-r md:border-b-0">
          {tab === "tickets" ? (
            <TicketList tickets={tickets} selectedId={selectedTicket} onSelect={setSelectedTicket} />
          ) : (
            <ConversationList conversations={conversations} selectedId={selectedSession} onSelect={setSelectedSession} />
          )}
        </aside>
        <main className="min-w-0 p-4">
          {tab === "tickets" ? (
            ticket ? (
              <TicketDetail key={ticket.ticket_id} ticket={ticket} user={signIn}
                onDecided={refresh} onOpenConversation={openConversation} />
            ) : (
              <Placeholder text="Pick a ticket to see the AI's notes and decide it." />
            )
          ) : selectedSession ? (
            <ConversationView key={selectedSession} sessionId={selectedSession} user={signIn}
              onChanged={refresh} onOpenTicket={(id) => { setSelectedTicket(id); setTab("tickets"); }} />
          ) : (
            <Placeholder text="Pick a conversation to read it or take over from the AI." />
          )}
        </main>
      </div>
      )}
    </div>
  );
}

function TabButton({ isActive, onClick, children }: { isActive: boolean; onClick: () => void; children: React.ReactNode }) {
  return (
    <button role="tab" aria-selected={isActive} onClick={onClick}
      className={`rounded-md px-3 py-1.5 font-medium ${isActive ? "bg-surface text-fg shadow-sm" : "text-muted hover:text-fg"}`}>
      {children}
    </button>
  );
}

function Placeholder({ text }: { text: string }) {
  return <p className="mt-10 text-center text-sm text-muted">{text}</p>;
}

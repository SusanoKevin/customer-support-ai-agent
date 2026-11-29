"use client";
import { useState } from "react";
import type { Ticket } from "@/lib/agentApi";
import { TEAM_LABELS, filterTickets, formatAge, type StatusFilter, type TeamFilter } from "@/lib/agentConsole";
import { AiTag, PriorityTag, SlaTag } from "./Tags";

interface TicketListProps {
  tickets: Ticket[];
  selectedId: string | null;
  onSelect: (id: string) => void;
}

const TEAMS: TeamFilter[] = ["all", "billing", "technical", "account_security", "general"];

export function TicketList({ tickets, selectedId, onSelect }: TicketListProps) {
  const [status, setStatus] = useState<StatusFilter>("open");
  const [team, setTeam] = useState<TeamFilter>("all");
  const shown = filterTickets(tickets, status, team);

  return (
    <div className="flex flex-col">
      <div className="flex gap-2 border-b border-line p-3 text-xs">
        <select aria-label="Status" value={status} onChange={(e) => setStatus(e.target.value as StatusFilter)}
          className="rounded-md border border-line bg-surface-2 px-2 py-1">
          <option value="open">Open</option>
          <option value="resolved">Resolved</option>
        </select>
        <select aria-label="Team" value={team} onChange={(e) => setTeam(e.target.value as TeamFilter)}
          className="flex-1 rounded-md border border-line bg-surface-2 px-2 py-1">
          {TEAMS.map((t) => <option key={t} value={t}>{t === "all" ? "All teams" : TEAM_LABELS[t]}</option>)}
        </select>
      </div>
      {shown.length === 0 && <p className="p-4 text-xs text-muted">No {status} tickets{team === "all" ? "" : ` for ${TEAM_LABELS[team]}`}.</p>}
      <ul className="max-h-[70dvh] overflow-y-auto md:max-h-none">
        {shown.map((t) => (
          <li key={t.ticket_id}>
            <button onClick={() => onSelect(t.ticket_id)} aria-current={t.ticket_id === selectedId}
              className={`w-full border-b border-line px-3 py-2.5 text-left hover:bg-surface-2 ${t.ticket_id === selectedId ? "bg-surface-2" : ""}`}>
              <div className="flex flex-wrap items-center gap-1.5">
                <span className="font-mono text-[11px] text-muted">{t.ticket_id}</span>
                {t.source === "ai_agent" ? <AiTag /> : <span className="text-[10px] text-muted">via {t.source === "email" ? "email" : "staff"}</span>}
                <PriorityTag priority={t.priority} />
                <SlaTag ticket={t} />
                <span className="ml-auto text-[11px] text-muted">{TEAM_LABELS[t.team]}</span>
              </div>
              <p className="mt-1 line-clamp-2 text-xs">{t.summary}</p>
              <p className="mt-0.5 text-[11px] text-muted">
                {t.customer ? `${t.customer.name} · ${t.customer.tier}` : "Unverified customer"} · {formatAge(t.created_at)}
                {t.owner ? ` · ${t.owner}` : " · unassigned"}
              </p>
            </button>
          </li>
        ))}
      </ul>
    </div>
  );
}

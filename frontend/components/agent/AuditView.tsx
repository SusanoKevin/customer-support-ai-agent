"use client";
import { useEffect, useState } from "react";
import { agentApi, type AuditEvent, type DeskUser } from "@/lib/agentApi";

/** Every desk action, allowed or refused, newest first (log P21). Team lead and admin only; the backend checks. */
export function AuditView({ user }: { user: DeskUser }) {
  const [events, setEvents] = useState<AuditEvent[] | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    const timer = setTimeout(() => {
      agentApi.audit(user).then(setEvents).catch((e: unknown) => setError(e instanceof Error ? e.message : "The audit log could not load."));
    }, 0);
    return () => clearTimeout(timer);
  }, [user]);

  if (error) return <p role="alert" className="text-sm text-bad">{error}</p>;
  if (!events) return <p className="text-sm text-muted">Loading audit log...</p>;
  return (
    <div className="overflow-x-auto rounded-2xl border border-line bg-surface">
      <table className="w-full text-left text-xs">
        <thead className="text-muted">
          <tr className="border-b border-line">
            {["When", "Who", "Role", "Action", "On", "Result"].map((h) => <th key={h} className="px-3 py-2 font-medium">{h}</th>)}
          </tr>
        </thead>
        <tbody>
          {events.map((e, i) => (
            <tr key={i} className="border-b border-line last:border-0">
              <td className="px-3 py-1.5 whitespace-nowrap text-muted">{new Date(e.at).toLocaleString()}</td>
              <td className="px-3 py-1.5">{e.actor}</td>
              <td className="px-3 py-1.5 text-muted">{e.role}</td>
              <td className="px-3 py-1.5">{e.action.replace(/_/g, " ")}</td>
              <td className="px-3 py-1.5 font-mono">{e.target}</td>
              <td className={`px-3 py-1.5 ${e.allowed ? "" : "text-bad"}`}>{e.allowed ? e.detail || "done" : `refused: ${e.detail}`}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

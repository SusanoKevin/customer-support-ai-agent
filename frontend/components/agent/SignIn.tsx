"use client";
import { useState, type FormEvent } from "react";
import type { Role } from "@/lib/agentApi";
import { ROLE_LABELS } from "@/lib/agentConsole";

interface SignInProps {
  error: string | null;
  onSignIn: (name: string, role: Role) => Promise<void>;
}

const ROLE_HINTS: Record<Role, string> = {
  agent: "Works the queue, takes over chats. Cannot decide refunds.",
  approver: "Decides refunds up to $500 per ticket.",
  lead: "Decides any refund and reads the audit log.",
  admin: "Manages the desk and reads the audit log. Decides no refunds.",
};

/** Demo only: each visitor works in their own company and picks a role. A real desk uses the helpdesk's sign-in. */
export function SignIn({ error, onSignIn }: SignInProps) {
  const [name, setName] = useState("");
  const [role, setRole] = useState<Role>("approver");
  const [isBusy, setIsBusy] = useState(false);

  async function submit(e: FormEvent) {
    e.preventDefault();
    if (!name.trim()) return;
    setIsBusy(true);
    await onSignIn(name.trim(), role);
    setIsBusy(false);
  }

  return (
    <main className="flex min-h-dvh items-center justify-center px-4">
      <form onSubmit={submit} className="w-full max-w-sm rounded-2xl border border-line bg-surface p-6">
        <h1 className="text-lg font-semibold">Support Desk</h1>
        <p className="mt-1 text-xs text-muted">You are on the support team of your own demo company. Customers use the chat on the main site.</p>
        <label className="mt-5 block text-xs font-medium" htmlFor="agent-name">Your name (shown to customers)</label>
        <input id="agent-name" value={name} maxLength={60} onChange={(e) => setName(e.target.value)} autoComplete="name"
          className="mt-1 w-full rounded-lg border border-line bg-surface-2 px-3 py-2 text-sm outline-none focus:border-accent" />
        <fieldset className="mt-4">
          <legend className="text-xs font-medium">Your role</legend>
          <div className="mt-1 grid gap-1.5">
            {(Object.keys(ROLE_LABELS) as Role[]).map((r) => (
              <label key={r} className={`flex cursor-pointer gap-2 rounded-lg border px-3 py-2 text-xs ${role === r ? "border-accent" : "border-line"}`}>
                <input type="radio" name="role" value={r} checked={role === r} onChange={() => setRole(r)} className="mt-0.5" />
                <span><span className="font-medium">{ROLE_LABELS[r]}</span><span className="block text-muted">{ROLE_HINTS[r]}</span></span>
              </label>
            ))}
          </div>
        </fieldset>
        {error && <p role="alert" className="mt-3 text-xs text-bad">{error}</p>}
        <button type="submit" disabled={isBusy || !name.trim()}
          className="mt-5 w-full rounded-lg bg-accent px-3 py-2 text-sm font-medium text-on-accent disabled:opacity-40">
          {isBusy ? "Opening..." : "Open the desk"}
        </button>
      </form>
    </main>
  );
}

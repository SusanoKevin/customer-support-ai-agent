import { describe, expect, it } from "vitest";
import type { Ticket } from "../agentApi";
import { decisionError, defaultAmount, filterTickets, formatAge, isRefundTicket, slaStatus, ticketCharge, verdictLabel } from "../agentConsole";

function ticket(overrides: Partial<Ticket> = {}): Ticket {
  return {
    ticket_id: "tk_1", user_id: "u_1001", summary: "Refund request", reason: "refund_request", priority: "normal",
    team: "billing", source: "ai_agent", status: "open", created_at: "2026-11-19",
    packet: {
      charge_id: "ch_m1",
      triage: { verdict: "within_policy", rule: null, amount_usd: 30, charge_id: "ch_m1", limit_usd: 50,
        refundable_remaining_usd: 87, customer_reason: "seat removed" },
    },
    resolution: null, customer: null, session_id: "s1", response_target: "Respond within 4 business hours",
    owner: null, first_human_reply_at: null, messages: [], approval_requested_by: null, response_due_at: "2026-11-19T04:00:00+00:00",
    ...overrides,
  };
}

const form = { reviewer: "Kim", decision: "approve" as const, amount: "30", note: "Seat removed" };

describe("agent console helpers", () => {
  it("filters by status and team", () => {
    const tickets = [ticket(), ticket({ ticket_id: "tk_2", team: "general", status: "resolved" })];
    expect(filterTickets(tickets, "open", "all").map((t) => t.ticket_id)).toEqual(["tk_1"]);
    expect(filterTickets(tickets, "resolved", "general").map((t) => t.ticket_id)).toEqual(["tk_2"]);
    expect(filterTickets(tickets, "open", "technical")).toEqual([]);
  });

  it("prefills the amount the customer asked for", () => {
    expect(defaultAmount(ticket())).toBe("30.00");
    expect(defaultAmount(ticket({ packet: {} }))).toBe("");
  });

  it("knows refund tickets by their charge", () => {
    expect(isRefundTicket(ticket())).toBe(true);
    expect(isRefundTicket(ticket({ packet: { charge_id: null } }))).toBe(false);
  });

  it("labels the AI's triage note", () => {
    expect(verdictLabel(ticket())).toBe("Within policy");
    const over = ticket({ packet: { charge_id: "ch_m1", triage: { ...ticket().packet.triage!, verdict: "needs_exception", rule: "over_tier_limit" } } });
    expect(verdictLabel(over)).toBe("Needs an exception: over tier limit");
    expect(verdictLabel(ticket({ packet: {} }))).toBeNull();
  });

  it("accepts a valid approval, partial approval and denial", () => {
    expect(decisionError(form, ticket())).toBeNull();
    expect(decisionError({ ...form, amount: "12.50" }, ticket())).toBeNull();
    expect(decisionError({ ...form, decision: "deny", amount: "" }, ticket())).toBeNull();
  });

  it("refuses an approval with no amount, a bad amount, or more than is left", () => {
    expect(decisionError({ ...form, amount: "" }, ticket())).toMatch(/amount/i);
    expect(decisionError({ ...form, amount: "-5" }, ticket())).toMatch(/amount/i);
    expect(decisionError({ ...form, amount: "90" }, ticket())).toMatch(/\$87\.00/);
  });

  it("needs a name and a note, and only resolves tickets that are not refunds", () => {
    expect(decisionError({ ...form, note: "  " }, ticket())).toMatch(/note/i);
    expect(decisionError({ ...form, reviewer: "" }, ticket())).toMatch(/name/i);
    const general = ticket({ reason: "customer_requested_human", team: "general", packet: {} });
    expect(decisionError(form, general)).toMatch(/resolve/i);
    expect(decisionError({ ...form, decision: "resolve" }, general)).toBeNull();
  });

  it("shows a ticket date as a day, not as hours since midnight UTC", () => {
    const now = new Date(2026, 10, 28, 13, 0);
    expect(formatAge("2026-11-28", now)).toBe("today");
    expect(formatAge("2026-11-27", now)).toBe("2026-11-27");
    expect(formatAge(new Date(2026, 10, 28, 12, 50).toISOString(), now)).toBe("10 min ago");
  });

  it("prefills a duplicate-charge ticket with what is left on that charge", () => {
    const duplicate = ticket({
      reason: "duplicate_charge",
      packet: {
        charge_id: "ch_d3",
        records_checked: { charges: [
          { charge_id: "ch_d2", invoice_id: "in_d2", amount_usd: 240, billed_at: "2026-11-12", refundable_remaining_usd: 240 },
          { charge_id: "ch_d3", invoice_id: "in_d3", amount_usd: 240, billed_at: "2026-11-12", refundable_remaining_usd: 200 },
        ] },
      },
    });
    expect(ticketCharge(duplicate)?.invoice_id).toBe("in_d3");
    expect(defaultAmount(duplicate)).toBe("200.00");
    expect(decisionError({ ...form, amount: "210" }, duplicate)).toMatch(/\$200\.00/);
    expect(ticketCharge(ticket({ packet: {} }))).toBeNull();
  });
});

describe("response goal countdown (P19)", () => {
  const created = "2026-11-28T09:00:00+00:00";
  const due = "2026-11-28T13:00:00+00:00";
  const at = (h: number, m = 0) => new Date(Date.UTC(2026, 10, 28, h, m));

  it("counts down and turns amber at 70% and red at 90% of the time used", () => {
    expect(slaStatus(created, due, null, at(10))).toEqual({ level: "ok", label: "Respond in 3h 0m" });
    expect(slaStatus(created, due, null, at(12)).level).toBe("warn");
    expect(slaStatus(created, due, null, at(12, 40)).level).toBe("bad");
    expect(slaStatus(created, due, null, at(14))).toEqual({ level: "bad", label: "Overdue by 1h 0m" });
  });

  it("stops at the first reply: met or missed", () => {
    expect(slaStatus(created, due, "2026-11-28T10:00:00+00:00", at(15))).toEqual({ level: "met", label: "Responded in time" });
    expect(slaStatus(created, due, "2026-11-28T14:00:00+00:00", at(15))).toEqual({ level: "bad", label: "Responded late" });
  });
});

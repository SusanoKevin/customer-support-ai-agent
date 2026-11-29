import { beforeEach, describe, expect, it } from "vitest";
import { clearDraft, getDraft, resetDraftsForTests, setDraft } from "../drafts";
import { createLatestGuard } from "../latest";

describe("reply drafts (log F20)", () => {
  beforeEach(() => resetDraftsForTests());

  it("keeps a half-written reply per chat until it is sent", () => {
    setDraft("chat-a", "Hi, I'm Alex");
    setDraft("chat-b", "Checking now");
    expect(getDraft("chat-a")).toBe("Hi, I'm Alex");
    expect(getDraft("chat-b")).toBe("Checking now");
    clearDraft("chat-a");
    expect(getDraft("chat-a")).toBe("");
    expect(getDraft("chat-b")).toBe("Checking now");
  });

  it("forgets an emptied draft and returns an empty string for an unknown chat", () => {
    setDraft("chat-a", "x");
    setDraft("chat-a", "");
    expect(getDraft("chat-a")).toBe("");
    expect(getDraft("never-seen")).toBe("");
  });
});

describe("latest-response guard", () => {
  it("drops a response that arrives after a newer one was applied", () => {
    const guard = createLatestGuard();
    const older = guard.next();
    const newer = guard.next();
    expect(guard.accept(newer)).toBe(true);
    expect(guard.accept(older)).toBe(false);
  });

  it("accepts responses that arrive in order", () => {
    const guard = createLatestGuard();
    const first = guard.next();
    expect(guard.accept(first)).toBe(true);
    const second = guard.next();
    expect(guard.accept(second)).toBe(true);
  });
});

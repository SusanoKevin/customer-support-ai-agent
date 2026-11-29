// Unsent replies, one per chat, so switching tab or case never loses a half-written message (log F20).
// Kept for this browser tab (sessionStorage, like the desk sign-in), cleared only when the reply is sent.
const PREFIX = "desk-draft:";
let memory = new Map<string, string>(); // used when storage is blocked (private mode)

export function getDraft(chatId: string): string {
  try {
    return sessionStorage.getItem(PREFIX + chatId) ?? memory.get(chatId) ?? "";
  } catch {
    return memory.get(chatId) ?? "";
  }
}

export function setDraft(chatId: string, text: string): void {
  const next = new Map(memory);
  if (text) next.set(chatId, text);
  else next.delete(chatId);
  memory = next;
  try {
    if (text) sessionStorage.setItem(PREFIX + chatId, text);
    else sessionStorage.removeItem(PREFIX + chatId);
  } catch {
    // Storage blocked: the in-memory copy still covers this page view.
  }
}

export function clearDraft(chatId: string): void {
  setDraft(chatId, "");
}

export function resetDraftsForTests(): void {
  memory = new Map();
}

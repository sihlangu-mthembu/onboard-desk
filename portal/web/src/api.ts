// Thin client for the portal API. The case token is kept in sessionStorage (cleared when the tab closes).
export type Sample = { sample: string; label: string; injection: boolean; applicant: string };
export type Step = { key: string; label: string; done: boolean };
export type CaseView = {
  case_id: string; mode: string; status: string; decision: "approve" | "refer" | null;
  steps: Step[]; to_do: { check: string; text: string }[];
};

const KEY = "onboard-desk-case";

export function saveSession(caseId: string, token: string) {
  try { sessionStorage.setItem(KEY, JSON.stringify({ caseId, token })); } catch { /* storage may be unavailable */ }
}
export function loadSession(): { caseId: string; token: string } | null {
  try { return JSON.parse(sessionStorage.getItem(KEY) || "null"); } catch { return null; }
}
export function clearSession() {
  try { sessionStorage.removeItem(KEY); } catch { /* ignore */ }
}

async function json<T>(r: Response): Promise<T> {
  if (!r.ok) {
    const body = await r.json().catch(() => ({}));
    throw new Error(body.detail || `Request failed (${r.status})`);
  }
  return r.json();
}

export const getSamples = () => fetch("/api/samples").then((r) => json<{ mode: string; samples: Sample[] }>(r));

export const startDemo = (sample: string) =>
  fetch("/api/demo/cases", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ sample }) })
    .then((r) => json<{ case_id: string; token: string }>(r));

export const getCase = (caseId: string, token: string) =>
  fetch(`/api/cases/${caseId}`, { headers: { Authorization: `Bearer ${token}` } }).then((r) => json<CaseView>(r));

// Reads the server-sent-event stream and hands each piece of text to onDelta as it arrives.
export async function chat(caseId: string, token: string, message: string, onDelta: (t: string) => void) {
  const r = await fetch(`/api/cases/${caseId}/chat`, {
    method: "POST",
    headers: { "Content-Type": "application/json", Authorization: `Bearer ${token}` },
    body: JSON.stringify({ message }),
  });
  if (!r.ok || !r.body) throw new Error((await r.json().catch(() => ({}))).detail || "The assistant is unavailable.");
  const reader = r.body.getReader();
  const dec = new TextDecoder();
  let buf = "";
  for (;;) {
    const { value, done } = await reader.read();
    if (done) break;
    buf += dec.decode(value, { stream: true });
    const events = buf.split("\n\n");
    buf = events.pop() || "";
    for (const ev of events) {
      const data = ev.replace(/^data: /, "");
      if (data === "[DONE]") return;
      onDelta(JSON.parse(data).delta);
    }
  }
}

export function parseEvents(raw: string): string[] {
  // exported for tests: the text pieces in a block of server-sent events
  return raw.split("\n\n").map((e) => e.replace(/^data: /, "")).filter((d) => d && d !== "[DONE]").map((d) => JSON.parse(d).delta);
}

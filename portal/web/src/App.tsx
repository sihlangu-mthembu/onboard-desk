import { useEffect, useRef, useState } from "react";
import { CaseView, Sample, chat, clearSession, getCase, getSamples, loadSession, saveSession, startDemo } from "./api";

export default function App() {
  const [session, setSession] = useState(loadSession());
  return (
    <div className="shell">
      <header className="top">
        <div>
          <div className="brand">Onboard Desk</div>
          <div className="sub">Client onboarding (FICA) · synthetic data only</div>
        </div>
        {session && <button className="link" onClick={() => { clearSession(); setSession(null); }}>Start another application</button>}
      </header>
      {session ? <CasePage caseId={session.caseId} token={session.token} />
               : <Start onStarted={(id, t) => { saveSession(id, t); setSession({ caseId: id, token: t }); }} />}
    </div>
  );
}

function Start({ onStarted }: { onStarted: (caseId: string, token: string) => void }) {
  const [samples, setSamples] = useState<Sample[]>([]);
  const [mode, setMode] = useState("demo");
  const [error, setError] = useState("");
  const [filter, setFilter] = useState("all");
  useEffect(() => { getSamples().then((s) => { setSamples(s.samples); setMode(s.mode); }).catch((e) => setError(e.message)); }, []);
  const kinds = ["all", ...Array.from(new Set(samples.map((s) => s.label)))];
  const shown = samples.filter((s) => filter === "all" || s.label === filter);
  return (
    <main className="start">
      <section>
        <h1>Open an account</h1>
        <p className="lead">Upload your ID, a proof of address and a bank confirmation letter. We read them, check them against the
          FICA rules, and either approve you straight away or pass your application to a person with the exact reason.</p>
        {mode !== "live" && <p className="note">This is the offline demo. Pick one of the sample packs below: each was read by the live
          system on AWS, and the checks you'll see run on the real rules engine. Uploading your own documents needs the live service.</p>}
        {error && <p className="error">{error}</p>}
      </section>
      <section>
        <div className="row">
          <h2>Sample packs</h2>
          <select value={filter} onChange={(e) => setFilter(e.target.value)} aria-label="Filter sample packs">
            {kinds.map((k) => <option key={k} value={k}>{k}</option>)}
          </select>
        </div>
        <ul className="samples">
          {shown.map((s) => (
            <li key={s.sample}>
              <button onClick={() => startDemo(s.sample).then((r) => onStarted(r.case_id, r.token)).catch((e) => setError(e.message))}>
                <span className="who">{s.applicant}</span>
                <span className={s.label === "clean pack" ? "tag ok" : "tag"}>{s.label}{s.injection ? " · hidden instruction" : ""}</span>
              </button>
            </li>
          ))}
        </ul>
      </section>
    </main>
  );
}

function CasePage({ caseId, token }: { caseId: string; token: string }) {
  const [view, setView] = useState<CaseView | null>(null);
  const [error, setError] = useState("");
  useEffect(() => {
    let stop = false;
    const tick = () => getCase(caseId, token).then((v) => { if (!stop) { setView(v); if (!v.decision) setTimeout(tick, 1200); } })
      .catch((e) => setError(e.message));
    tick();
    return () => { stop = true; };
  }, [caseId, token]);
  if (error) return <main><p className="error">{error}</p></main>;
  if (!view) return <main><p>Loading your application…</p></main>;
  return (
    <main className="case">
      <section className="status">
        <h1>{view.decision === "approve" ? "You're approved" : view.decision === "refer" ? "We need a little more from you" : "Checking your documents"}</h1>
        <ol className="steps">
          {view.steps.map((s) => <li key={s.key} className={s.done ? "done" : ""}>{s.label}</li>)}
        </ol>
        {view.decision === "refer" && (
          <div className="todo">
            <h2>What happens next</h2>
            <p>A member of our onboarding team will look at your application. These are the points they will check with you:</p>
            <ul>{view.to_do.map((t) => <li key={t.check}>{t.text}</li>)}</ul>
          </div>
        )}
        <p className="meta">Application {view.case_id}</p>
      </section>
      <ChatPanel caseId={caseId} token={token} ready={!!view.decision} />
    </main>
  );
}

type Msg = { who: "you" | "assistant"; text: string };

function ChatPanel({ caseId, token, ready }: { caseId: string; token: string; ready: boolean }) {
  const [msgs, setMsgs] = useState<Msg[]>([]);
  const [input, setInput] = useState("");
  const [busy, setBusy] = useState(false);
  const end = useRef<HTMLDivElement>(null);
  useEffect(() => { end.current?.scrollIntoView({ block: "end" }); }, [msgs]);
  async function send(text: string) {
    if (!text.trim() || busy) return;
    setBusy(true);
    setInput("");
    setMsgs((m) => [...m, { who: "you", text }, { who: "assistant", text: "" }]);
    try {
      await chat(caseId, token, text, (d) => setMsgs((m) => {
        const copy = m.slice();
        copy[copy.length - 1] = { who: "assistant", text: copy[copy.length - 1].text + d };
        return copy;
      }));
    } catch (e) {
      setMsgs((m) => [...m.slice(0, -1), { who: "assistant", text: (e as Error).message }]);
    } finally {
      setBusy(false);
    }
  }
  return (
    <aside className="chat" aria-label="Ask about your application">
      <h2>Ask about your application</h2>
      <div className="msgs">
        {msgs.length === 0 && <p className="hint">For example: "Why is my application on hold?"</p>}
        {msgs.map((m, i) => <div key={i} className={`msg ${m.who}`}>{m.text || "…"}</div>)}
        <div ref={end} />
      </div>
      <form onSubmit={(e) => { e.preventDefault(); send(input); }}>
        <input value={input} onChange={(e) => setInput(e.target.value)} placeholder={ready ? "Type your question" : "Available once checks finish"}
               disabled={!ready || busy} maxLength={1000} aria-label="Your question" />
        <button disabled={!ready || busy || !input.trim()}>Send</button>
      </form>
    </aside>
  );
}

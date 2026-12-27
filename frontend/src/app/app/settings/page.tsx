"use client";

import { useState } from "react";
import Shell, { can, useMe } from "@/components/Shell";
import { ErrorBox, Loading, Msg, useAction, useLoad } from "@/components/ui";
import { api } from "@/lib/api";

type Faq = { q: string; a: string; keywords?: string[] };
type Rules = { weekdays?: number[]; times: string[]; per_slot: number };
type Settings = { values: { faqs?: Faq[]; visit_rules?: Rules }; environment: { demo_mode: boolean } };

function Faqs({ initial, editable }: { initial: Faq[]; editable: boolean }) {
  const [faqs, setFaqs] = useState(initial);
  const [msg, setMsg] = useState<string | null>(null);
  async function save() {
    setMsg(null);
    try {
      await api("/api/settings/faqs", { method: "PUT", json: { value: faqs.filter((f) => f.q.trim() && f.a.trim()) } });
      setMsg("Saved. The agent answers from these straight away.");
    } catch (e) { setMsg((e as Error).message); }
  }
  return (
    <section className="card stack">
      <div className="between"><h2>Answers to common questions</h2>
        {editable && <div className="row"><button className="btn" onClick={() => setFaqs([...faqs, { q: "", a: "" }])}>Add a question</button>
          <button className="btn primary" onClick={save}>Save answers</button></div>}</div>
      <p className="small muted">The agent answers common process questions (documents, booking, loans) from this list, and other company questions only from verified documents on the Knowledge page. Anything else goes to the team.</p>
      {msg && <p className="notice small">{msg}</p>}
      {faqs.map((f, i) => (
        <div key={i} className="grid g2" style={{ borderTop: "1px solid var(--line)", paddingTop: 12 }}>
          <div className="field"><label htmlFor={`q${i}`}>Question</label>
            <input id={`q${i}`} disabled={!editable} value={f.q} onChange={(e) => setFaqs(faqs.map((x, j) => j === i ? { ...x, q: e.target.value } : x))} /></div>
          <div className="field"><label htmlFor={`a${i}`}>Answer</label>
            <textarea id={`a${i}`} disabled={!editable} value={f.a} onChange={(e) => setFaqs(faqs.map((x, j) => j === i ? { ...x, a: e.target.value } : x))} /></div>
          {editable && <div><button className="btn small danger" onClick={() => setFaqs(faqs.filter((_, j) => j !== i))}>Remove</button></div>}
        </div>
      ))}
    </section>
  );
}

const WEEK = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"];

function Hours({ initial, editable }: { initial?: Rules; editable: boolean }) {
  const a = useAction();
  const [days, setDays] = useState<number[]>(initial?.weekdays || [0, 1, 2, 3, 4, 5]);
  const [times, setTimes] = useState((initial?.times || []).join(", "));
  const [per, setPer] = useState(initial?.per_slot || 2);
  return (
    <form className="card stack-s" onSubmit={(e) => { e.preventDefault(); a.run("save", () => api("/api/settings/visit_rules", { method: "PUT",
      json: { value: { weekdays: days, times: times.split(",").map((t) => t.trim()).filter(Boolean), per_slot: per } } }), "Saved. The agent offers these times from now on."); }}>
      <h2>Site visit times</h2>
      <fieldset disabled={!editable || !!a.busy} style={{ border: 0, padding: 0, margin: 0 }} className="stack-s">
        <div className="row">{WEEK.map((d, i) => <label key={d} className="row" style={{ gap: 6, margin: 0 }}><input type="checkbox" checked={days.includes(i)} onChange={(e) => setDays(e.target.checked ? [...days, i] : days.filter((x) => x !== i))} /> {d}</label>)}</div>
        <div className="grid g2"><div className="field"><label htmlFor="vt">Start times, 24-hour clock</label><input id="vt" required value={times} onChange={(e) => setTimes(e.target.value)} placeholder="10:00, 12:00, 15:00" /></div>
          <div className="field"><label htmlFor="vp">Visits at the same time, for each project</label><input id="vp" type="number" min={1} max={50} value={per} onChange={(e) => setPer(Number(e.target.value))} /></div></div>
      </fieldset>
      {editable && <button className="btn primary" disabled={!!a.busy}>Save times</button>}
      <Msg m={a.msg} />
    </form>
  );
}

function SettingsView() {
  const me = useMe();
  const s = useLoad<Settings>("/api/settings");
  const a = useAction();
  if (s.error) return <ErrorBox error={s.error} retry={s.reload} />;
  if (!s.data) return <Loading rows={6} />;
  const edit = can(me, "settings.manage");
  return (
    <div className="stack">
      <Hours initial={s.data.values.visit_rules} editable={edit} />
      <Faqs initial={s.data.values.faqs || []} editable={edit} />
      {can(me, "demo.reset") && s.data.environment.demo_mode && (
        <section className="card stack-s">
          <h2>Reset the demo</h2>
          <p className="small muted">Deletes the demo workspace&apos;s leads, calls and visits, including ones visitors made, and restores the original fictional data. It takes about a minute. Connections and imported client data stay.</p>
          <div><button className="btn danger" disabled={!!a.busy} onClick={() => { if (window.confirm("Delete all demo activity and start again?")) a.run("reset", () => api("/api/demo/reset", { method: "POST" }), "The demo is back to its original state."); }}>{a.busy ? "Resetting…" : "Reset the demo"}</button></div>
          <Msg m={a.msg} />
        </section>
      )}
    </div>
  );
}

export default function SettingsPage() {
  return <Shell title="Common answers and visit times"><SettingsView /></Shell>;
}

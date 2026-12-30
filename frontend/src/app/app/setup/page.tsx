"use client";

import Link from "next/link";
import Shell from "@/components/Shell";
import { Section } from "@/components/Intel";
import { ErrorBox, Loading, Msg, useAction, useLoad } from "@/components/ui";
import { api } from "@/lib/api";
import { day } from "@/lib/format";

type Setup = {
  steps: { key: string; title: string; done: boolean; detail: string; where: string }[];
  gate: { key: string; title: string; needs_person: boolean; done: boolean; by: string | null; at: string | null }[];
  ready: boolean; activated_at: string | null; is_demo: boolean;
};
const WHERE: Record<string, [string, string]> = {
  company: ["/app/workspace/", "Review"], integrations: ["/app/integrations/", "Connect"], keys: ["/app/keys/", "Add keys"], team: ["/app/team/", "Add people"],
  inventory: ["/app/imports/", "Import units"], knowledge: ["/app/knowledge/", "Add documents"], test: ["/app/calls/", "See calls"],
};
const WHY: Record<string, string> = {
  company: "Your company name, country, time zone and the greeting callers hear.",
  address: "An https address where Dograh can reach this server.",
  keys: "Groq answers first; a second Groq key is used if the first one fails.",
  voice: "Deepgram listens. Rumik speaks.",
  dograh: "Dograh answers the phone and uses ESTARA for every fact.",
  number: "The number your customers call. Add the same number in Dograh.",
  team: "At least one salesperson, so enquiries have an owner.",
  inventory: "The agent offers only units whose price and availability were confirmed recently.",
  knowledge: "Brochures, payment plans and policies. Only verified documents are used in answers.",
  test_call: "Ring your number, or use a browser call, and check that the transcript arrives.",
};

function Wizard() {
  const s = useLoad<Setup>("/api/workspace/setup");
  const a = useAction();
  if (s.error) return <ErrorBox error={s.error} retry={s.reload} />;
  if (!s.data) return <Loading rows={8} />;
  const d = s.data, done = d.steps.filter((x) => x.done).length, next = d.steps.find((x) => !x.done);
  return (
    <div className="stack" style={{ maxWidth: 860 }}>
      <section className="card stack-s">
        <div className="between"><h2>{d.activated_at ? `Live since ${day(d.activated_at)}` : next ? `Next: ${next.title.toLowerCase()}` : "Every step is done"}</h2><span className="small muted num">{done} of {d.steps.length} steps</span></div>
        <div className="bar" role="img" aria-label={`${done} of ${d.steps.length} steps done`}><span style={{ width: `${(done / d.steps.length) * 100}%` }} /></div>
        <p className="small muted">Each step is checked against the real connection or record, so it ticks itself.</p>
        {d.is_demo && <p className="notice small">This is the demo workspace. Its people and units are fictional; connections you add here are real.</p>}
      </section>
      <section className="card"><ol className="steps">{d.steps.map((x, i) => (
        <li key={x.key}>
          <span className={`tick ${x.done ? "done" : ""}`} aria-label={x.done ? "Done" : "To do"}>{x.done ? "✓" : i + 1}</span>
          <div><div style={{ fontWeight: 650 }}>{x.title}</div><div className="small" style={{ color: "var(--ink-2)" }}>{WHY[x.key]}</div><div className="tiny muted">{x.detail}</div></div>
          <Link className={`btn small ${x === next ? "primary" : ""}`} href={WHERE[x.where][0]}>{x.done ? "Open" : WHERE[x.where][1]}</Link>
        </li>))}</ol></section>
      <Section title="Before real customers call" hint="All of these must be true">
        <ul className="steps">{d.gate.map((g) => (
          <li key={g.key}>
            <span className={`tick ${g.done ? "done" : ""}`} aria-label={g.done ? "Done" : "Open"}>{g.done ? "✓" : ""}</span>
            <div><div>{g.title}</div><div className="tiny muted">{g.needs_person ? (g.by ? `Signed off by ${g.by}, ${day(g.at)}` : "A person signs this off") : g.done ? "Seen in your records" : "Ticks itself when it happens"}</div></div>
            {g.needs_person ? <button className="btn small" disabled={!!a.busy} onClick={() => {
              if (g.done || window.confirm(`Sign off: ${g.title}? Your name and the time are recorded.`)) a.run(g.key, () => api("/api/workspace/setup/sign-off", { method: "POST", json: { key: g.key, done: !g.done } })).then(s.reload);
            }}>{g.done ? "Undo" : "Sign off"}</button> : <span />}
          </li>))}</ul>
        <Msg m={a.msg} />
        {!d.activated_at && <button className="btn primary" disabled={!d.ready || !!a.busy} onClick={() => a.run("go", () => api("/api/workspace/activate", { method: "POST" }), "This company is live.").then(s.reload)}>Go live</button>}
        {!d.ready && !d.activated_at && <p className="tiny muted">The button works once every step and check above is done.</p>}
      </Section>
    </div>
  );
}

export default function SetupPage() {
  return <Shell title="Setup"><Wizard /></Shell>;
}

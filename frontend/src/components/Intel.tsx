"use client";

import Link from "next/link";
import { useState, type ReactNode } from "react";
import { api } from "@/lib/api";
import { clock, label, when } from "@/lib/format";
import type { Action, Concern, Match, Need, Properties, Qualification } from "@/lib/intel";
import { can, useMe } from "./Shell";
import { Badge, Dialog, Msg, useAction } from "./ui";

const NEED: Record<Need["state"], [string, string]> = {
  stated: ["Said", "ok"], inferred: ["Agent's guess", "brass"], conflicting: ["Conflicting", "bad"], unknown: ["Not known", ""],
};

/** 8.2: what they want, and how sure we are of each item. */
export function Requirements({ rows }: { rows: Need[] }) {
  const known = rows.filter((r) => r.state !== "unknown"), missing = rows.filter((r) => r.state === "unknown");
  return (
    <div className="stack-s">
      {known.length === 0 && <p className="small muted">Nothing recorded yet.</p>}
      <dl style={{ margin: 0 }}>{known.map((r) => (
        <div key={r.key} className="need">
          <dt>{r.label}</dt>
          <dd>{r.value}{r.must_have && <span className="tiny muted"> (must have)</span>}
            {r.note && <div className="tiny" style={{ color: r.state === "conflicting" ? "var(--danger)" : "var(--ink-3)" }}>{r.note}</div>}</dd>
          <Badge tone={NEED[r.state][1]}>{NEED[r.state][0]}</Badge>
        </div>))}</dl>
      {missing.length > 0 && <p className="small muted">Still to ask: {missing.map((r) => r.label.toLowerCase()).join(", ")}.</p>}
    </div>
  );
}

const LEVEL: Record<string, string> = { high: "ok", medium: "warm", low: "bad", unknown: "" };

/** 8.3: indicators, each with its reason; the score is a sum of the factors shown. */
export function Readiness({ q }: { q: Qualification }) {
  return (
    <div className="stack-s">
      <dl style={{ margin: 0 }}>{q.indicators.map((i) => (
        <div key={i.key} className="need">
          <dt>{i.label}</dt>
          <dd>{i.because}{i.evidence.length > 0 && <div className="tiny muted">{i.evidence.slice(0, 2).join("; ")}</div>}</dd>
          <Badge tone={LEVEL[i.level]}>{label(i.level)}</Badge>
        </div>))}</dl>
      <details><summary>How the score of {q.score} is made up</summary>
        <dl style={{ margin: "8px 0 0" }}>{q.factors.map((f) => (
          <div key={f.factor} className="need"><dt>{f.factor}</dt><dd className="small">{f.reason}</dd><span className="num small">{f.points} of {f.max}</span></div>
        ))}</dl>
        <p className="tiny muted" style={{ marginTop: 8 }}>{q.how}</p>
      </details>
    </div>
  );
}

const FIT: Record<string, [string, string]> = {
  pass: ["Within budget", "ok"], stretch: ["Above a flexible budget", "brass"], fail: ["Over budget", "bad"], unknown: ["Budget not known", ""],
};

function MatchCard({ m }: { m: Match }) {
  const [text, tone] = FIT[m.budget_fit.result] || FIT.unknown;
  return (
    <div className="card tight stack-s">
      <div className="between"><Link href={`/app/property/?id=${m.id}`} style={{ fontWeight: 650 }}>{m.name}</Link><span className="price num" style={{ fontSize: 15 }}>{m.price}</span></div>
      <div className="row" style={{ gap: 6 }}>
        <Badge tone={m.availability_confirmed ? (m.availability === "Sold out" ? "bad" : "ok") : "bad"}>{m.availability_confirmed ? m.availability : "Availability not confirmed"}</Badge>
        <Badge tone={tone}>{text}</Badge>
        {m.relations.filter((r) => ["visit", "favourite", "rejected"].includes(r)).map((r) => <Badge key={r}>{label(r)}</Badge>)}
      </div>
      {m.why && <p className="small">{m.why}</p>}
      {m.does_not_meet.length > 0 && <p className="small" style={{ color: "var(--danger)" }}>Does not meet: {m.does_not_meet.join("; ")}</p>}
      {m.missing_information.length > 0 && <p className="small muted">Not known: {m.missing_information.join("; ")}</p>}
      <p className="tiny muted">{m.budget_fit.detail}. {m.last_confirmed ? `Last confirmed ${when(m.last_confirmed)}.` : "Never confirmed."} Record <code>{m.unit_id}</code></p>
    </div>
  );
}

/** 8.4: what was matched and why, what was ruled out and why. */
export function PropertyIntel({ p }: { p: Properties }) {
  const last = p.searches[p.searches.length - 1];
  return (
    <div className="stack-s">
      {p.matched.length > 0 ? <div className="grid g2">{p.matched.map((m) => <MatchCard key={m.id} m={m} />)}</div>
        : <p className="small muted">{last ? "Nothing in the inventory met everything they asked for." : "No properties matched yet."}</p>}
      {p.discussed.length > 0 && <p className="small">Also discussed: {p.discussed.map((m) => m.name).join(", ")}</p>}
      {(p.rejected.length > 0 || (last?.rejected.length ?? 0) > 0) && (
        <details><summary>Ruled out</summary>
          <ul className="small" style={{ margin: "8px 0 0", paddingLeft: 18 }}>
            {p.rejected.map((m) => <li key={m.id}>{m.name}: {m.why || "the buyer said no"}</li>)}
            {last?.rejected.map((r, i) => <li key={`s${i}`}>{r.name}: {r.does_not_meet.join("; ")}</li>)}
          </ul></details>
      )}
      {last && <p className="tiny muted">Last search {when(last.at)}, for {Object.entries(last.for).map(([k, v]) => `${k.replace(/_/g, " ")} ${v}`).join(", ")}.</p>}
    </div>
  );
}

const STATUS: Record<string, [string, string]> = { open: ["Open", "bad"], answered: ["Answered", "brass"], resolved: ["Settled", "ok"] };

/** 8.5: their worries in their own words, with a suggested reply. */
export function Concerns({ rows, reload, showCall }: { rows: Concern[]; reload: () => void; showCall?: boolean }) {
  const me = useMe();
  const a = useAction();
  if (!rows.length) return <p className="small muted">No concerns raised.</p>;
  return (
    <div className="stack">
      <Msg m={a.msg} />
      {rows.map((c) => (
        <div key={c.id} className="stack-s" style={{ borderBottom: "1px solid var(--line)", paddingBottom: 14 }}>
          <div className="between"><strong>{c.text}</strong>
            <span className="row" style={{ gap: 6 }}>{c.needs_human && <Badge tone="brass">Needs a person</Badge>}<Badge>{label(c.category)}</Badge><Badge tone={STATUS[c.status]?.[1]}>{STATUS[c.status]?.[0] || c.status}</Badge></span></div>
          {c.exact_words && <p className="quote">&ldquo;{c.exact_words}&rdquo;</p>}
          {c.context && <p className="tiny muted">{c.context}</p>}
          {c.recommended_response && <p className="small"><strong>Suggested reply:</strong> {c.recommended_response}</p>}
          <div className="row">
            {can(me, "leads.write") && (["open", "answered", "resolved"] as const).filter((s) => s !== c.status).map((s) => (
              <button key={s} className="btn small" disabled={!!a.busy} onClick={() => a.run(c.id, () => api(`/api/concerns/${c.id}`, { method: "PATCH", json: { status: s } })).then(reload)}>
                {s === "resolved" ? "Mark settled" : s === "answered" ? "Mark answered" : "Reopen"}</button>))}
            {showCall && c.call_id && <Link className="small" href={`/app/call/?id=${c.call_id}`}>Open the call</Link>}
            {c.source === "transcript" && <span className="tiny muted">Found in the transcript</span>}
          </div>
        </div>
      ))}
    </div>
  );
}

function local(iso: string | null): string {
  const d = iso ? new Date(iso) : new Date();
  return new Date(d.getTime() - d.getTimezoneOffset() * 60000).toISOString().slice(0, 16);
}

/** 8.6: what to do next. Accepting makes a task; nothing is sent or confirmed by itself. */
export function Actions({ rows, reload, showLead }: { rows: Action[]; reload: () => void; showLead?: boolean }) {
  const me = useMe();
  const a = useAction();
  const [edit, setEdit] = useState<{ a: Action; mode: "edit" | "dismiss" } | null>(null);
  const [title, setTitle] = useState("");
  const [due, setDue] = useState("");
  const write = can(me, "leads.write");
  const decide = async (x: Action, json: Record<string, unknown>, done: string) => {
    await a.run(x.id, () => api(`/api/actions/${x.id}`, { method: "POST", json }), done);
    setEdit(null); reload();
  };
  const open = rows.filter((x) => x.status === "open"), decided = rows.filter((x) => x.status !== "open");
  return (
    <div className="stack">
      <Msg m={a.msg} />
      {!open.length && <p className="small muted">Nothing is waiting.</p>}
      {open.map((x) => (
        <div key={x.id} className="stack-s" style={{ borderBottom: "1px solid var(--line)", paddingBottom: 14 }}>
          <div className="between" style={{ alignItems: "flex-start", flexWrap: "nowrap" }}>
            <strong>{x.title}</strong>
            {x.priority >= 90 && <Badge tone="brass">Do first</Badge>}
          </div>
          <p className="small" style={{ color: "var(--ink-2)" }}>{x.reason}</p>
          {showLead && <Link className="small" href={`/app/lead/?id=${x.lead_id}`}>{x.lead || "Unknown caller"}</Link>}
          {write && (
            <div className="row">
              {x.kind === "confirm_visit"
                ? <Link className="btn small primary" href="/app/visits/?status=requested">Go to site visits</Link>
                : <button className="btn small primary" disabled={!!a.busy} onClick={() => decide(x, { decision: "accept" }, "Added to your tasks.")}>Make it a task</button>}
              <button className="btn small" disabled={!!a.busy} onClick={() => { setTitle(x.title); setDue(local(x.due_at)); setEdit({ a: x, mode: "edit" }); }}>Edit first</button>
              <button className="btn small ghost" disabled={!!a.busy} onClick={() => { setTitle(""); setEdit({ a: x, mode: "dismiss" }); }}>Dismiss</button>
            </div>
          )}
        </div>
      ))}
      {decided.length > 0 && (
        <details><summary>Already decided ({decided.length})</summary>
          <ul className="small" style={{ margin: "8px 0 0", paddingLeft: 18 }}>{decided.map((x) => (
            <li key={x.id}>{x.title} <span className="muted">({x.status === "dismissed" ? `dismissed${x.dismiss_reason ? `: ${x.dismiss_reason}` : ""}` : "made a task"})</span></li>))}</ul></details>
      )}
      {edit && (
        <Dialog title={edit.mode === "edit" ? "Edit and make it a task" : "Dismiss this suggestion"} onClose={() => setEdit(null)}>
          <form className="stack" onSubmit={(e) => {
            e.preventDefault();
            decide(edit.a, edit.mode === "edit" ? { decision: "accept", title, due_at: new Date(due).toISOString() } : { decision: "dismiss", reason: title || null },
              edit.mode === "edit" ? "Added to your tasks." : "Dismissed.");
          }}>
            <div className="field"><label htmlFor="at">{edit.mode === "edit" ? "What to do" : "Why (optional)"}</label>
              <input id="at" required={edit.mode === "edit"} minLength={edit.mode === "edit" ? 3 : 0} value={title} onChange={(e) => setTitle(e.target.value)} /></div>
            {edit.mode === "edit" && <div className="field"><label htmlFor="ad">Due</label><input id="ad" type="datetime-local" required value={due} onChange={(e) => setDue(e.target.value)} /></div>}
            <button className="btn primary" disabled={!!a.busy}>{edit.mode === "edit" ? "Add to tasks" : "Dismiss"}</button>
          </form>
        </Dialog>
      )}
    </div>
  );
}

export function Section({ title, children, hint, id }: { title: string; children: ReactNode; hint?: ReactNode; id?: string }) {
  return (
    <section className="card stack-s" id={id}>
      <div className="between"><h2 style={{ fontSize: 17 }}>{title}</h2>{hint && <span className="small muted">{hint}</span>}</div>
      {children}
    </section>
  );
}

const JOURNEY: Record<string, string> = {
  enquiry: "Enquiry", call: "Call", stage: "Stage", concern: "Concern", handover: "Handed over", requirement: "Requirement",
  signal: "Buying signal", follow_up: "Follow-up", match: "Property matched", visit: "Site visit", deal: "Deal",
};

/** 8.8: the whole relationship in order. */
export function Journey({ rows }: { rows: { at: string; kind: string; text: string; ref: string | null }[] }) {
  if (!rows.length) return <p className="small muted">Nothing yet.</p>;
  return (
    <ul className="timeline">{[...rows].reverse().map((j, i) => (
      <li key={i} className={j.kind === "concern" ? "objection" : j.kind === "signal" || j.kind === "visit" ? "buying_signal" : ""}>
        <div className="small">{["enquiry", "call"].includes(j.kind) && j.ref ? <Link href={`/app/call/?id=${j.ref}`}>{j.text}</Link> : j.text}</div>
        <div className="tiny muted">{JOURNEY[j.kind] || label(j.kind)}, {when(j.at)}</div>
      </li>))}</ul>
  );
}

export { clock };

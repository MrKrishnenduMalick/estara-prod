"use client";

import Link from "next/link";
import { Suspense, useState } from "react";
import { useSearchParams } from "next/navigation";
import Shell, { can, useMe } from "@/components/Shell";
import { Actions, Concerns, Journey, PropertyIntel, Readiness, Requirements, Section } from "@/components/Intel";
import { Badge, Dialog, ErrorBox, Loading, Msg, Temp, VisitStatus, useAction, useLoad } from "@/components/ui";
import { api } from "@/lib/api";
import type { Member, Task, Transfer, Visit } from "@/lib/dash";
import type { Profile } from "@/lib/intel";
import type { Card, LeadRow, Rec } from "@/lib/types";
import { ago, duration, label, when } from "@/lib/format";

type Lead = LeadRow & {
  notes: string | null; properties: (Card & { relations: string[] })[]; visits: Visit[]; tasks: Task[];
  calls: { id: string; summary: string | null }[]; statuses: { value: string; label: string }[]; transfers: Transfer[];
};

function BookVisit({ lead, done }: { lead: Lead; done: () => void }) {
  const me = useMe();
  const [pid, setPid] = useState(lead.properties[0]?.id || "");
  const slots = useLoad<{ slot_id: string; time: string; left: number }[]>(pid ? `/api/visits/slots/${pid}` : null);
  const a = useAction();
  if (!lead.properties.length) return <p className="small muted">Match a property to this customer first.</p>;
  return (
    <div className="stack-s">
      <div className="field"><label htmlFor="vp">Property</label>
        <select id="vp" value={pid} onChange={(e) => setPid(e.target.value)}>{lead.properties.map((p) => <option key={p.id} value={p.id}>{p.name}</option>)}</select></div>
      {slots.error && <p className="small muted">{slots.error}</p>}
      <p className="small muted">{can(me, "visits.confirm") ? "Choosing a time books and confirms it." : "Choosing a time asks a colleague to confirm it."}</p>
      <div className="row">{slots.data?.slice(0, 8).map((s) => (
        <button key={s.slot_id} className="btn small" disabled={!!a.busy} onClick={async () => {
          if (await a.run("book", () => api("/api/visits", { method: "POST", json: { lead_id: lead.id, property_id: pid, slot_id: s.slot_id } }))) done();
        }}>{s.time}</button>))}</div>
      <Msg m={a.msg} />
    </div>
  );
}

const CHANNEL: Record<string, string> = { email: "Email", whatsapp: "WhatsApp", sms: "SMS", call: "Phone calls", recording: "Call recording", transcription: "Transcription" };

function Consent({ p, id, reload }: { p: Profile; id: string; reload: () => void }) {
  const me = useMe();
  const a = useAction();
  const [f, setF] = useState({ kind: "whatsapp", status: "granted", evidence: "" });
  const [send, setSend] = useState({ channel: "whatsapp", at: "" });
  const [open, setOpen] = useState<"consent" | "send" | null>(null);
  const latest = Object.entries(CHANNEL).map(([k, t]) => [t, p.consents.find((c) => c.kind === k)] as const).filter(([, c]) => c);
  return (
    <div className="stack-s">
      {latest.length ? <dl style={{ margin: 0 }}>{latest.map(([t, c]) => (
        <div key={t} className="need"><dt>{t}</dt><dd className="small">{c!.evidence ? `“${c!.evidence}”` : label(c!.method)}<div className="tiny muted">{when(c!.at)}</div></dd>
          <Badge tone={c!.status === "granted" ? "ok" : "bad"}>{{ granted: "Agreed", denied: "Declined", withdrawn: "Opted out" }[c!.status]}</Badge></div>))}</dl>
        : <p className="small muted">No permissions recorded. Follow-up messages need the customer&apos;s agreement first.</p>}
      {p.messages.map((m) => <p key={m.id} className="small">{CHANNEL[m.channel]} message {m.status === "scheduled" ? `goes ${when(m.scheduled_at)}` : label(m.status).toLowerCase()}{m.error ? <span className="muted">. {m.error}</span> : ""}</p>)}
      {can(me, "leads.write") && <div className="row"><button className="btn small" onClick={() => setOpen("send")}>Schedule a message</button><button className="btn small" onClick={() => setOpen("consent")}>Record a permission</button></div>}
      <Msg m={a.msg} />
      {open === "consent" && <Dialog title="Record a permission" onClose={() => setOpen(null)}>
        <form className="stack" onSubmit={async (e) => { e.preventDefault();
          if (await a.run("c", () => api(`/api/leads/${id}/consents`, { method: "POST", json: f }), "Saved.")) { setOpen(null); reload(); } }}>
          <div className="grid g2"><div className="field"><label htmlFor="ck">For</label><select id="ck" value={f.kind} onChange={(e) => setF({ ...f, kind: e.target.value })}>{Object.entries(CHANNEL).map(([k, t]) => <option key={k} value={k}>{t}</option>)}</select></div>
            <div className="field"><label htmlFor="cs">They</label><select id="cs" value={f.status} onChange={(e) => setF({ ...f, status: e.target.value })}><option value="granted">Agreed</option><option value="denied">Declined</option><option value="withdrawn">Opted out</option></select></div></div>
          <div className="field"><label htmlFor="ce">What they said, or where it is written</label><input id="ce" required minLength={3} value={f.evidence} onChange={(e) => setF({ ...f, evidence: e.target.value })} /></div>
          <Msg m={a.msg} /><button className="btn primary" disabled={!!a.busy}>Save</button></form></Dialog>}
      {open === "send" && <Dialog title="Schedule a follow-up message" onClose={() => setOpen(null)}>
        <form className="stack" onSubmit={async (e) => { e.preventDefault();
          if (await a.run("s", () => api(`/api/leads/${id}/messages`, { method: "POST", json: { channel: send.channel, scheduled_at: new Date(send.at).toISOString() } }), "Scheduled.")) { setOpen(null); reload(); } }}>
          <div className="field"><label htmlFor="sc">Channel</label><select id="sc" value={send.channel} onChange={(e) => setSend({ ...send, channel: e.target.value })}><option value="whatsapp">WhatsApp</option><option value="email">Email</option><option value="sms">SMS</option></select></div>
          <div className="field"><label htmlFor="sa">When</label><input id="sa" type="datetime-local" required value={send.at} onChange={(e) => setSend({ ...send, at: e.target.value })} /></div>
          <p className="small muted">The approved message for this channel is sent. If nobody replies in three days, a task is created for a person.</p>
          <Msg m={a.msg} /><button className="btn primary" disabled={!!a.busy}>Schedule</button></form></Dialog>}
    </div>
  );
}

const TABS = [["brief", "Before you call"], ["props", "Properties"], ["journey", "Journey"], ["calls", "Calls"]] as const;

function LeadView() {
  const id = useSearchParams().get("id");
  const me = useMe();
  const lead = useLoad<Lead>(id ? `/api/leads/${id}` : null);
  const prof = useLoad<Profile>(id ? `/api/leads/${id}/profile` : null);
  const team = useLoad<Member[]>("/api/team");
  const a = useAction();
  const [tab, setTab] = useState<(typeof TABS)[number][0]>("brief");
  const [note, setNote] = useState("");
  const [recs, setRecs] = useState<{ results: Rec[]; relaxed: string[] } | null>(null);
  const [booking, setBooking] = useState(false);
  const write = can(me, "leads.write");
  const reload = () => { lead.reload(); prof.reload(); };
  const patch = (json: Record<string, unknown>) => a.run("patch", () => api(`/api/leads/${id}`, { method: "PATCH", json })).then(reload);

  if (!id) return <ErrorBox error="No lead was chosen." />;
  if (lead.error || prof.error) return <ErrorBox error={lead.error || prof.error || ""} retry={reload} />;
  if (!lead.data || !prof.data) return <Loading rows={8} />;
  const l = lead.data, p = prof.data, c = p.customer;
  const summary = l.calls.find((x) => x.summary)?.summary;
  return (
    <div className="stack">
      <section className="card">
        <div className="between" style={{ alignItems: "flex-start" }}>
          <div className="stack-s">
            <div className="row"><h2 style={{ fontSize: 24 }}>{c.name || "Unknown caller"}</h2><Temp t={c.temperature} /><span className="num muted">Score {c.score}</span></div>
            <p>{[c.phone && <a key="p" href={`tel:${c.phone}`}>{c.phone}</a>, c.email && <a key="e" href={`mailto:${c.email}`}>{c.email}</a>].filter(Boolean).map((x, i) => <span key={i}>{i ? ", " : ""}{x}</span>)}
              {!c.phone && !c.email && <span className="muted">No contact details yet</span>}</p>
            <p className="small muted">{c.source}, first contact {when(c.first_contact)}. Last contact {ago(c.last_interaction)}.{c.projects.length ? ` Interested in ${c.projects.slice(0, 3).join(", ")}.` : ""}</p>
            {c.other_enquiries.length > 0 && <p className="small">Same person, other enquiries: {c.other_enquiries.map((o) => <Link key={o.id} href={`/app/lead/?id=${o.id}`} style={{ marginRight: 8 }}>{o.stage}</Link>)}</p>}
          </div>
          <div className="row">
            <button className="btn" disabled={!!a.busy} onClick={() => a.run("rec", async () => setRecs(await api("/api/properties/recommend", { method: "POST", json: { lead_id: id } })))}>Match properties now</button>
            {can(me, "visits.write") && <button className="btn primary" onClick={() => setBooking(true)}>Book a visit</button>}
          </div>
        </div>
      </section>
      <Msg m={a.msg} />
      {booking && <Dialog title="Book a site visit" onClose={() => setBooking(false)}><BookVisit lead={l} done={() => { setBooking(false); reload(); }} /></Dialog>}
      {recs && (
        <Section title="Matches right now" hint={<button className="btn small ghost" onClick={() => setRecs(null)}>Close</button>}>
          {recs.relaxed?.length > 0 && <p className="notice small">No exact match: these widen the {recs.relaxed.join(" and ")}.</p>}
          {recs.results.length === 0 && <p className="small muted">Nothing available fits these needs.</p>}
          <div className="grid g3">{recs.results.map((r) => (
            <div key={r.property_id} className="card tight stack-s"><Link href={`/app/property/?id=${r.property_id}`} style={{ fontWeight: 650 }}>{r.name}</Link>
              <div className="small">{r.where}, {r.price}</div><div className="tiny">Fits: {r.why_it_fits.join(", ")}</div><div className="tiny muted">To know: {r.limitation}</div></div>))}</div>
        </Section>
      )}
      <div className="layout-2">
        <div className="stack">
          <div className="tabs" role="tablist" aria-label="Customer">{TABS.map(([k, t]) => <button key={k} role="tab" aria-selected={tab === k} onClick={() => setTab(k)}>{t}</button>)}</div>
          {tab === "brief" && <>
            {summary && <Section title="Last conversation"><p>{summary}</p></Section>}
            <Section title="What they want"><Requirements rows={p.requirements} /></Section>
            <Section title="Their concerns"><Concerns rows={p.concerns} reload={reload} showCall /></Section>
            <Section title="How ready they are"><Readiness q={p.qualification} /></Section>
          </>}
          {tab === "props" && <Section title="Properties" hint={l.properties.length > 1 ? <Link href={`/app/compare/?lead=${l.id}&ids=${l.properties.slice(0, 3).map((x) => x.id).join(",")}`}>Compare them</Link> : undefined}><PropertyIntel p={p.properties} /></Section>}
          {tab === "journey" && <Section title="From first enquiry to now"><Journey rows={p.journey} /></Section>}
          {tab === "calls" && <Section title="Calls">{p.calls.length ? p.calls.map((x) => (
            <div key={x.id} className="stack-s" style={{ borderBottom: "1px solid var(--line)", paddingBottom: 10 }}>
              <div className="between"><Link href={`/app/call/?id=${x.id}`}>{when(x.started_at)}</Link><span className="small muted">{duration(x.duration)}, {x.has_transcript ? "transcript" : "no transcript"}</span></div>
              <p className="small" style={{ color: "var(--ink-2)" }}>{l.calls.find((y) => y.id === x.id)?.summary}</p></div>)) : <p className="small muted">No calls.</p>}</Section>}
        </div>
        <aside className="stack">
          <Section title="What to do next"><Actions rows={p.actions} reload={reload} /></Section>
          <Section title="Stage and owner">
            <div className="field"><label htmlFor="st">Stage</label>
              <select id="st" disabled={!write} value={l.status} onChange={(e) => patch({ status: e.target.value })}>{l.statuses.map((s) => <option key={s.value} value={s.value}>{s.label}</option>)}</select></div>
            <div className="field"><label htmlFor="ag">Salesperson</label>
              <select id="ag" disabled={!write} value={l.agent_id || ""} onChange={(e) => patch({ assigned_to: e.target.value })}>
                <option value="" disabled>Nobody yet</option>{team.data?.filter((m) => m.active && m.role !== "admin").map((m) => <option key={m.id} value={m.id}>{m.name}</option>)}</select></div>
          </Section>
          <Section title="Site visits">{l.visits.length ? l.visits.map((v) => (
            <div key={v.id} className="stack-s" style={{ borderBottom: "1px solid var(--line)", paddingBottom: 10 }}>
              <div className="small" style={{ fontWeight: 600 }}>{v.when}</div><div className="small">{v.property}</div><VisitStatus s={v.status} />
              {v.confirmed_by && <div className="tiny muted">Confirmed by {v.confirmed_by}</div>}
              {can(me, "visits.confirm") && ["requested", "reschedule_requested"].includes(v.status) && <div><button className="btn small primary" disabled={!!a.busy}
                onClick={() => a.run("v", () => api(`/api/visits/${v.id}`, { method: "PATCH", json: { status: "confirmed" } }), "Visit confirmed.").then(reload)}>Confirm</button></div>}
            </div>)) : <p className="small muted">None yet.</p>}</Section>
          <Section title="Tasks">{l.tasks.filter((t) => t.status === "open").length ? l.tasks.filter((t) => t.status === "open").map((t) => (
            <div key={t.id} className="between small"><span>{t.note || label(t.kind)}<br /><span className={t.overdue ? "badge bad" : "tiny muted"}>{t.overdue ? "Overdue" : when(t.due_at)}</span></span>
              {write && <button className="btn small" disabled={!!a.busy} onClick={() => a.run("t", () => api(`/api/tasks/${t.id}`, { method: "PATCH", json: { status: "done" } })).then(reload)}>Done</button>}</div>)) : <p className="small muted">No open tasks.</p>}</Section>
          <Section title="Permissions and messages"><Consent p={p} id={id} reload={reload} /></Section>
          {can(me, "deals.write") && <Section title="Deals">{p.deals.map((d) => <p key={d.id} className="small">{d.title}: <Badge tone={d.outcome === "won" ? "ok" : d.outcome === "lost" ? "bad" : "warm"}>{d.stage_label}</Badge></p>)}
            <button className="btn small" disabled={!!a.busy} onClick={() => a.run("d", () => api("/api/deals", { method: "POST", json: { lead_id: id, property_id: p.properties.matched[0]?.id || null } }), "Deal opened.").then(reload)}>Open a deal</button></Section>}
          {l.transfers.length > 0 && <Section title="Handovers">{l.transfers.map((t) => <p key={t.id} className="small">{t.reason} <Badge tone={t.status === "transferred" ? "ok" : t.status === "failed" ? "bad" : "brass"}>{label(t.status)}</Badge><br /><span className="tiny muted">{when(t.at)}</span></p>)}</Section>}
          <Section title="Notes">
            {l.notes && <p className="small" style={{ whiteSpace: "pre-wrap" }}>{l.notes}</p>}
            {write && <form className="stack-s" onSubmit={async (e) => { e.preventDefault();
              if (note.trim() && await a.run("n", () => api(`/api/leads/${id}/notes`, { method: "POST", json: { text: note.trim() } }))) { setNote(""); reload(); } }}>
              <label htmlFor="nt" className="sr-only">Add a note</label><textarea id="nt" value={note} onChange={(e) => setNote(e.target.value)} placeholder="Add a note for the team" />
              <button className="btn small" disabled={!note.trim() || !!a.busy}>Add note</button></form>}
          </Section>
        </aside>
      </div>
    </div>
  );
}

export default function LeadPage() {
  return <Shell title="Customer"><Suspense><LeadView /></Suspense></Shell>;
}

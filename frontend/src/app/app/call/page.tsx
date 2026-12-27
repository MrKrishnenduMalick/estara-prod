"use client";

import Link from "next/link";
import { Suspense, useEffect, useRef, useState } from "react";
import { useSearchParams } from "next/navigation";
import Shell, { can, useMe } from "@/components/Shell";
import { Actions, Concerns, PropertyIntel, Readiness, Requirements, Section } from "@/components/Intel";
import { Badge, ErrorBox, Loading, Msg, Temp, useAction, useLoad } from "@/components/ui";
import { api, file } from "@/lib/api";
import { clock, day, duration, label, when } from "@/lib/format";
import type { CallRecord } from "@/lib/intel";
import type { CallRow } from "@/lib/dash";

type Detail = CallRow & { summary: string | null;
  tool_calls: { tool: string; arguments: Record<string, unknown>; result: Record<string, unknown>; ok: boolean; ms: number | null }[] };

const REC: Record<string, [string, string]> = {
  not_enabled: ["Recording is off", "Calls are not recorded for this company. An administrator can change this in Company settings."],
  consent_missing: ["Not kept", "The caller did not clearly agree to recording, so nothing was kept."],
  pending: ["Not here yet", "The recording has not arrived from the phone system."],
  not_supplied: ["No recording received", "The phone system did not send a recording for this call."],
  failed: ["Could not be stored", ""],
  deleted: ["Deleted", ""],
};

function Player({ id, rec, seek, reload }: { id: string; rec: CallRecord["recording"]; seek: { t: number; n: number } | null; reload: () => void }) {
  const a = useAction();
  const [src, setSrc] = useState<string | null>(null);
  const audio = useRef<HTMLAudioElement>(null);
  useEffect(() => () => { if (src) URL.revokeObjectURL(src); }, [src]);
  useEffect(() => {
    if (seek && audio.current) { audio.current.currentTime = seek.t; audio.current.play().catch(() => {}); }
  }, [seek]);
  if (rec.status !== "available") {
    const [t, d] = REC[rec.status] || [label(rec.status), ""];
    return <div className="stack-s"><Badge>{t}</Badge><p className="small muted">{d || rec.detail || ""}</p></div>;
  }
  const load = () => a.run("load", async () => setSrc(URL.createObjectURL(await file(`/api/calls/${id}/recording`))));
  const save = () => a.run("save", async () => {
    const url = URL.createObjectURL(await file(`/api/calls/${id}/recording/download`));
    const link = document.createElement("a");
    link.href = url; link.download = `estara-call-${id.slice(0, 8)}`; link.click();
    setTimeout(() => URL.revokeObjectURL(url), 5000);
  });
  return (
    <div className="stack-s">
      {src ? <audio ref={audio} controls src={src} aria-label="Call recording" /> : rec.can_play
        ? <button className="btn" disabled={!!a.busy} onClick={load}>{a.busy === "load" ? "Loading…" : "Play the recording"}</button>
        : <p className="small muted">Your role cannot play recordings.</p>}
      <div className="row">
        {rec.can_download && <button className="btn small" disabled={!!a.busy} onClick={save}>Download</button>}
        {rec.can_delete && <button className="btn small danger" disabled={!!a.busy} onClick={() => {
          if (window.confirm("Delete this recording now? It cannot be brought back.")) a.run("del", () => api(`/api/calls/${id}/recording`, { method: "DELETE" }), "Deleted.").then(reload);
        }}>Delete</button>}
      </div>
      <p className="tiny muted">The caller agreed to be recorded. Deleted automatically on {day(rec.expires_at)}. Every play and download is logged.</p>
      <Msg m={a.msg} />
    </div>
  );
}

const ENDED: Record<string, string> = { user_hangup: "Caller hung up", "customer-ended-call": "Caller hung up", transferred: "Transferred to the team" };
const TABS = [["story", "Conversation"], ["needs", "Requirements"], ["props", "Properties"], ["facts", "Fact check"]] as const;

function CallView() {
  const id = useSearchParams().get("id");
  const me = useMe();
  const r = useLoad<CallRecord>(id ? `/api/calls/${id}/intelligence` : null);
  const d = useLoad<Detail>(id ? `/api/calls/${id}` : null);
  const a = useAction();
  const [tab, setTab] = useState<(typeof TABS)[number][0]>("story");
  const [q, setQ] = useState("");
  const [seek, setSeek] = useState<{ t: number; n: number } | null>(null);
  const [mark, setMark] = useState<number | null>(null);
  if (!id) return <ErrorBox error="No call was chosen." />;
  if (r.error) return <ErrorBox error={r.error} retry={r.reload} />;
  if (!r.data) return <Loading rows={8} />;
  const { call: c, intelligence: x, transcript, concerns, actions, recording } = r.data;
  const wrong = x?.unsupported_claims || [];
  const jump = (line: number, at: number | null) => {
    setMark(line);
    document.getElementById(`line-${line}`)?.scrollIntoView({ behavior: "smooth", block: "center" });
    if (at != null && recording.status === "available") setSeek((p) => ({ t: at, n: (p?.n ?? 0) + 1 }));
  };
  const hits = q.trim() ? transcript.filter((s) => s.text.toLowerCase().includes(q.trim().toLowerCase())).length : 0;
  const lineRef = (l: { line: number; text: string; at_seconds: number | null; speaker: string }, extra?: string) => (
    <li key={`${l.line}-${extra || ""}`}><button className="link small" style={{ textAlign: "left" }} onClick={() => jump(l.line, l.at_seconds)}>&ldquo;{l.text}&rdquo;</button>
      <span className="tiny muted"> {l.speaker === "agent" ? "agent" : "customer"}{l.at_seconds != null ? `, ${clock(l.at_seconds)}` : ""}{extra ? `. ${extra}` : ""}</span></li>
  );
  return (
    <div className="stack">
      <section className="card">
        <div className="between">
          <div className="stack-s">
            <div className="row"><h2>{c.lead_id ? <Link href={`/app/lead/?id=${c.lead_id}`}>{c.lead || "Unknown caller"}</Link> : "Unknown caller"}</h2><Temp t={c.temperature} />
              {c.status === "in_progress" && <Badge tone="ok">In progress</Badge>}{c.status === "missed" && <Badge tone="bad">Missed</Badge>}</div>
            <p className="small muted">{when(c.started_at)}, {c.duration != null ? duration(c.duration) : "length not known"}, {c.channel === "phone" ? "phone call" : c.channel === "web" ? "browser call" : "typed demo call"}
              {c.caller_number ? ` from ${c.caller_number}` : ""}{c.ended_reason ? `. ${ENDED[c.ended_reason] || label(c.ended_reason)}` : ""}</p>
          </div>
          {can(me, "leads.write") && <button className="btn small" disabled={!!a.busy} onClick={() => a.run("again", () => api(`/api/calls/${id}/intelligence/rebuild`, { method: "POST" }), "Read again.").then(r.reload)}>
            {a.busy ? "Reading…" : "Read this call again"}</button>}
        </div>
        {d.data?.summary && <p style={{ marginTop: 12 }}>{d.data.summary}</p>}
        <Msg m={a.msg} />
      </section>
      {wrong.length > 0 && <p className="notice bad" role="alert">The agent said {wrong.length === 1 ? "something" : `${wrong.length} things`} your records do not support. <button className="link" onClick={() => setTab("facts")}>See what to correct</button></p>}
      <div className="layout-2">
        <div className="stack">
          <div className="tabs" role="tablist" aria-label="Call record">{TABS.map(([k, t]) => (
            <button key={k} role="tab" aria-selected={tab === k} onClick={() => setTab(k)}>{t}{k === "facts" && wrong.length ? ` (${wrong.length})` : ""}</button>))}</div>
          {tab === "story" && (
            <>
              {x && (x.conversation.commitments.length > 0 || x.conversation.customer_questions.length > 0 || x.conversation.moments.length > 0) && (
                <Section title="Worth knowing">
                  {x.conversation.unresolved_questions.length > 0 && <p className="notice warn small"><strong>Still unanswered:</strong> {x.conversation.unresolved_questions.join("; ")}</p>}
                  {x.conversation.commitments.length > 0 && <div><h3>What was promised</h3><ul className="quotes">{x.conversation.commitments.map((l) => lineRef(l))}</ul></div>}
                  {x.conversation.customer_questions.length > 0 && <div><h3>What they asked</h3><ul className="quotes">{x.conversation.customer_questions.map((l) => lineRef(l, l.answered === false ? "Not answered" : undefined))}</ul></div>}
                  {x.conversation.moments.length > 0 && <div><h3>Important moments</h3><ul className="quotes">{x.conversation.moments.map((l) => lineRef(l, l.why))}</ul></div>}
                </Section>
              )}
              <Section title="Transcript" hint={c.transcript_status === "available" ? `${transcript.length} lines` : undefined}>
                {transcript.length > 0 ? (
                  <>
                    <div className="field"><label htmlFor="find" className="sr-only">Find in this transcript</label>
                      <input id="find" type="search" placeholder="Find in this transcript" value={q} onChange={(e) => setQ(e.target.value)} />
                      {q.trim() && <span className="tiny muted">{hits} line{hits === 1 ? "" : "s"}</span>}</div>
                    <div>{transcript.map((s, i) => {
                      const hit = q.trim() && s.text.toLowerCase().includes(q.trim().toLowerCase());
                      const bad = s.speaker === "agent" && wrong.some((w) => s.text.includes(w.said) || w.said.includes(s.text));
                      return (
                        <div key={i} id={`line-${i}`} className={`line ${s.speaker} ${mark === i || hit ? "marked" : ""} ${bad ? "wrong" : ""}`}>
                          <button className="at num" disabled={s.at_seconds == null} title={recording.status === "available" ? "Play from here" : undefined} onClick={() => jump(i, s.at_seconds)}>{clock(s.at_seconds)}</button>
                          <span className="who">{s.speaker === "agent" ? "Agent" : "Customer"}</span><span className="text">{s.text}{bad && <Badge tone="bad">Not supported by your records</Badge>}</span>
                        </div>);
                    })}</div>
                  </>
                ) : <p className="small muted">{{ expired: "The transcript was deleted at the end of its retention period.", not_supplied: "The phone system did not send a transcript for this call.",
                  empty: "Nobody spoke on this call." }[c.transcript_status] || (c.status === "in_progress" ? "The transcript arrives when the call ends." : "There is no transcript.")}</p>}
              </Section>
            </>
          )}
          {tab === "needs" && (x?.requirements && x.qualification ? <>
            <Section title="What they want"><Requirements rows={x.requirements} /></Section>
            <Section title="How ready they are"><Readiness q={x.qualification} /></Section></> : <p className="notice">No customer record is linked to this call.</p>)}
          {tab === "props" && (x?.properties ? <Section title="Properties"><PropertyIntel p={x.properties} /></Section> : <p className="notice">No properties were looked up on this call.</p>)}
          {tab === "facts" && (
            <>
              <Section title="Statements to correct">
                {x?.fact_check !== "done" ? <p className="small muted">This call could not be checked: there is no transcript.</p>
                  : wrong.length === 0 ? <p className="small">Every price, date, offer and availability the agent stated matched your records and this call&apos;s lookups.</p>
                    : wrong.map((w, i) => <div key={i} className="stack-s"><p className="quote">&ldquo;{w.said}&rdquo;</p><p className="small" style={{ color: "var(--danger)" }}>{w.problems.join("; ")}</p></div>)}
                <p className="tiny muted">The check reads the transcript after the call. It finds statements about price, availability, dates, offers and guarantees; it does not judge everything that was said.</p>
              </Section>
              <Section title="What the agent looked up">
                {d.data?.tool_calls.length ? <div className="table-wrap"><table><thead><tr><th>Lookup</th><th>Asked with</th><th>Result</th></tr></thead>
                  <tbody>{d.data.tool_calls.map((t, i) => (
                    <tr key={i}><td>{label(t.tool)}</td>
                      <td className="wrap tiny">{Object.entries(t.arguments).map(([k, v]) => `${k.replace(/_/g, " ")}: ${Array.isArray(v) ? v.join(", ") : String(v)}`).join("; ") || "—"}</td>
                      <td>{t.ok ? <Badge tone="ok">{label(String(t.result?.status || "ok"))}</Badge> : <Badge tone="bad">Failed</Badge>}</td></tr>))}</tbody></table></div>
                  : <p className="small muted">No lookups.</p>}
              </Section>
            </>
          )}
        </div>
        <aside className="stack">
          <Section title="Recording"><Player id={id} rec={recording} seek={seek} reload={r.reload} /></Section>
          <Section title="What to do next"><Actions rows={actions} reload={r.reload} /></Section>
          <Section title="Concerns"><Concerns rows={concerns} reload={r.reload} /></Section>
          <Section title="Call details">
            <dl className="kv">
              <dt>AI disclosed</dt><dd>{c.disclosure_given_at ? "Yes, in the greeting" : "Not recorded"}</dd>
              <dt>Recording consent</dt><dd>{label(c.recording_consent)}</dd>
              <dt>Transcript read by</dt><dd>{x?.language_model.status === "used" ? x.language_model.model : "Rules only"}</dd>
              <dt>Reference</dt><dd><code className="tiny">{c.reference}</code></dd>
            </dl>
          </Section>
        </aside>
      </div>
    </div>
  );
}

export default function CallPage() {
  return <Shell title="Call"><Suspense><CallView /></Suspense></Shell>;
}

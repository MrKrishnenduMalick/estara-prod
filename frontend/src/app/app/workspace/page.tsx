"use client";

import Link from "next/link";
import { useState } from "react";
import Shell, { can, useMe } from "@/components/Shell";
import { Section } from "@/components/Intel";
import { ErrorBox, Loading, Msg, useAction, useLoad } from "@/components/ui";
import { api } from "@/lib/api";

type S = { company_name: string; agent_name: string; market: string; markets: { key: string; name: string; currency: string; legal_review: string }[]; timezone: string; is_demo: boolean; transfer_number: string;
  inventory_stale_days: number; agent_notes: string; llm_call_analysis: boolean; call_rules: { recording_enabled: boolean; disclosure: string }; disclosure_preview: string; recording_retention_days: number;
  retention: { recording_max: number; transcript: number; audit: number }; call_limits: { offer_handover_after: number; maximum: number } };

function Form({ s, reload }: { s: S; reload: () => void }) {
  const me = useMe(), edit = can(me, "settings.manage");
  const a = useAction();
  const [f, setF] = useState({ company_name: s.company_name, agent_name: s.agent_name, market: s.market, timezone: s.timezone, transfer_number: s.transfer_number, inventory_stale_days: s.inventory_stale_days,
    agent_notes: s.agent_notes, llm_call_analysis: s.llm_call_analysis, recording_enabled: s.call_rules.recording_enabled, recording_retention_days: s.recording_retention_days, disclosure: s.call_rules.disclosure || "" });
  const [ack, setAck] = useState(false);
  const m = s.markets.find((x) => x.key === f.market);
  const turnsOn = f.recording_enabled && !s.call_rules.recording_enabled;
  const save = async (e: React.FormEvent) => { e.preventDefault();
    const r = await a.run("save", () => api<{ set_up_agent_again: boolean }>("/api/workspace/settings", { method: "PUT", json: { ...f, recording_acknowledged: ack } }),
      "Saved. If you changed the name, greeting, notes, recording or transfer number, set up the agent again in Integrations.");
    if (r) reload(); };
  const text = (k: "company_name" | "agent_name" | "timezone" | "transfer_number", t: string, extra: Record<string, unknown> = {}) => (
    <div className="field"><label htmlFor={k}>{t}</label><input id={k} value={f[k]} onChange={(e) => setF({ ...f, [k]: e.target.value })} {...extra} /></div>);
  return (
    <form className="stack" style={{ maxWidth: 860 }} onSubmit={save}>
      <fieldset disabled={!edit || !!a.busy} style={{ border: 0, padding: 0, margin: 0 }} className="stack">
        <Section title="Company">
          <div className="grid g2">{text("company_name", "Company name", { required: true, minLength: 2 })}{text("agent_name", "Agent's name", { required: true, minLength: 2 })}
            <div className="field"><label htmlFor="market">Country</label><select id="market" value={f.market} onChange={(e) => setF({ ...f, market: e.target.value })}>{s.markets.map((x) => <option key={x.key} value={x.key}>{x.name}</option>)}</select></div>
            {text("timezone", "Time zone", { placeholder: "Asia/Dubai" })}</div>
          {m && <p className="notice warn small">Have a lawyer in {m.name} approve your call wording before real customers call. Laws to review: {m.legal_review}.</p>}
        </Section>
        <Section title="Calls">
          <div className="field"><label>What callers hear first</label><p className="quote">{s.disclosure_preview}</p></div>
          <details><summary>Use your own wording</summary><div className="field" style={{ paddingTop: 10 }}><label htmlFor="disc">Greeting</label><textarea id="disc" maxLength={600} value={f.disclosure} onChange={(e) => setF({ ...f, disclosure: e.target.value })} />
            <p className="tiny muted">It must say that the caller is speaking to an AI and that the call is transcribed. Leave empty for the standard greeting.</p></div></details>
          {text("transfer_number", "Number for transfers to your sales team", { placeholder: "+971…", pattern: "\\+[0-9]{8,15}" })}
          <p className="tiny muted">Empty: the agent books a callback instead. Calls run up to {s.call_limits.maximum / 60} minutes; a person is offered after {s.call_limits.offer_handover_after / 60}.</p>
          <div className="field"><label htmlFor="notes">Anything the agent should know about how you work</label><textarea id="notes" maxLength={3000} value={f.agent_notes} onChange={(e) => setF({ ...f, agent_notes: e.target.value })} placeholder="For example: we speak to brokers on weekdays only." />
            <p className="tiny muted">Not for prices or availability. Those come from your inventory.</p></div>
        </Section>
        <Section title="Recording">
          <label className="row" style={{ fontSize: 14 }}><input type="checkbox" checked={f.recording_enabled} onChange={(e) => setF({ ...f, recording_enabled: e.target.checked })} /> Record calls when the caller agrees</label>
          {turnsOn && <label className="row notice warn" style={{ flexWrap: "nowrap", fontWeight: 500 }}><input type="checkbox" required checked={ack} onChange={(e) => setAck(e.target.checked)} /> <span>Recording is lawful for us in {m?.name}, and I understand that every caller is asked and only those who agree are recorded.</span></label>}
          <div className="field" style={{ maxWidth: 260 }}><label htmlFor="rd">Delete recordings after (days, at most {s.retention.recording_max})</label><input id="rd" type="number" min={1} max={s.retention.recording_max} value={f.recording_retention_days} onChange={(e) => setF({ ...f, recording_retention_days: Number(e.target.value) })} /></div>
          <p className="tiny muted">Transcripts are deleted after {Math.round(s.retention.transcript / 30.4)} months and audit records after {Math.round(s.retention.audit / 30.4)} months.</p>
        </Section>
        <Section title="Data">
          <div className="field" style={{ maxWidth: 320 }}><label htmlFor="stale">Stop offering a unit not confirmed for (days)</label><input id="stale" type="number" min={1} max={180} value={f.inventory_stale_days} onChange={(e) => setF({ ...f, inventory_stale_days: Number(e.target.value) })} /></div>
          <label className="row" style={{ fontSize: 14 }}><input type="checkbox" checked={f.llm_call_analysis} onChange={(e) => setF({ ...f, llm_call_analysis: e.target.checked })} /> Let the language model read finished transcripts for concerns, promises and questions</label>
          <p className="tiny muted">Phone numbers and email addresses are removed before a transcript is sent. Every point it finds must quote the transcript or it is dropped.</p>
        </Section>
      </fieldset>
      <Msg m={a.msg} />
      {edit ? <div className="row"><button className="btn primary" disabled={!!a.busy}>{a.busy ? "Saving…" : "Save"}</button><Link className="small" href="/app/integrations/">Integrations</Link></div> : <p className="small muted">Only an administrator can change these.</p>}
    </form>
  );
}

function View() {
  const s = useLoad<S>("/api/workspace/settings");
  if (s.error) return <ErrorBox error={s.error} retry={s.reload} />;
  if (!s.data) return <Loading rows={8} />;
  return <Form s={s.data} reload={s.reload} />;
}

export default function WorkspacePage() {
  return <Shell title="Company settings"><View /></Shell>;
}

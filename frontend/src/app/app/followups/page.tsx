"use client";

import Link from "next/link";
import { useState } from "react";
import Shell, { can, useMe } from "@/components/Shell";
import { Section } from "@/components/Intel";
import { Badge, Empty, ErrorBox, Loading, Msg, useAction, useLoad } from "@/components/ui";
import { api } from "@/lib/api";
import { label, when } from "@/lib/format";
import type { Message } from "@/lib/intel";

type Template = { id: string; channel: string; name: string; language: string; subject: string | null; body: string; variables: string[]; approved: boolean };
type Data = { messages: Message[]; templates: Template[]; limits: { per_enquiry: number; attempts: number; no_reply_days: number } };
const CHANNEL: Record<string, string> = { email: "Email", whatsapp: "WhatsApp", sms: "SMS (US and Australia)" };
const TONE: Record<string, string> = { scheduled: "warm", sent: "ok", delivered: "ok", replied: "ok", failed: "bad", blocked: "brass" };

function Edit({ t, reload }: { t: Template; reload: () => void }) {
  const a = useAction();
  const [f, setF] = useState({ subject: t.subject || "", body: t.body, name: t.name, language: t.language });
  const save = (approved: boolean) => a.run("save", () => api(`/api/messages/templates/${t.id}`, { method: "PUT",
    json: { ...f, subject: f.subject || null, variables: t.variables, approved } }), approved ? "Approved. It can be sent now." : "Saved. It is not sent until approved.").then(reload);
  return (
    <div className="stack-s">
      {t.channel === "email" && <div className="field"><label htmlFor={`s${t.id}`}>Subject</label><input id={`s${t.id}`} value={f.subject} onChange={(e) => setF({ ...f, subject: e.target.value })} /></div>}
      <div className="field"><label htmlFor={`b${t.id}`}>Message</label><textarea id={`b${t.id}`} rows={6} value={f.body} onChange={(e) => setF({ ...f, body: e.target.value })} /></div>
      <p className="tiny muted">{"{{name}}, {{company}}, {{agent}} and {{property}}"} are filled in for each customer.</p>
      {t.channel === "whatsapp" && <div className="grid g2"><div className="field"><label htmlFor={`n${t.id}`}>Template name approved by Meta</label><input id={`n${t.id}`} value={f.name} onChange={(e) => setF({ ...f, name: e.target.value })} /></div>
        <div className="field"><label htmlFor={`l${t.id}`}>Language code</label><input id={`l${t.id}`} value={f.language} onChange={(e) => setF({ ...f, language: e.target.value })} /></div></div>}
      <div className="row"><button className="btn small primary" disabled={!!a.busy} onClick={() => save(true)}>Approve this wording</button><button className="btn small" disabled={!!a.busy} onClick={() => save(false)}>Save as draft</button></div>
      <Msg m={a.msg} />
    </div>
  );
}

function View() {
  const me = useMe();
  const a = useAction();
  const d = useLoad<Data>("/api/messages");
  if (d.error) return <ErrorBox error={d.error} retry={d.reload} />;
  if (!d.data) return <Loading />;
  const { limits: m } = d.data;
  return (
    <div className="stack">
      <p className="small muted">Sent only to customers who agreed, at most {m.per_enquiry} messages in 30 days. If nobody replies within {m.no_reply_days} days, a person gets a task. A reply of STOP ends it.</p>
      <Msg m={a.msg} />
      {d.data.messages.length === 0 ? <Empty>No messages yet. The agent schedules one when a caller asks for it, or you can from a customer&apos;s page.</Empty> : (
        <div className="table-wrap"><table><thead><tr><th>Customer</th><th>Channel</th><th>When</th><th>Status</th><th /></tr></thead>
          <tbody>{d.data.messages.map((x) => (
            <tr key={x.id}><td><Link href={`/app/lead/?id=${x.lead_id}`}>{x.lead || "Unknown caller"}</Link></td><td>{CHANNEL[x.channel]?.split(" ")[0]}</td>
              <td className="small">{when(x.sent_at || x.scheduled_at)}</td><td className="wrap"><Badge tone={TONE[x.status]}>{label(x.status)}</Badge>{x.error && <div className="tiny muted">{x.error}</div>}</td>
              <td>{x.status === "scheduled" && can(me, "leads.write") && <button className="btn small" disabled={!!a.busy} onClick={() => a.run(x.id, () => api(`/api/messages/${x.id}/cancel`, { method: "POST" }), "Cancelled.").then(d.reload)}>Cancel</button>}</td></tr>))}</tbody></table></div>)}
      <Section title="Message wording" hint="Nothing is sent until an administrator approves the wording">
        {d.data.templates.map((t) => (
          <details key={t.id}><summary>{CHANNEL[t.channel]} <Badge tone={t.approved ? "ok" : "brass"}>{t.approved ? "Approved" : "Not approved"}</Badge></summary>
            <div style={{ padding: "12px 0" }}>{can(me, "settings.manage") ? <Edit t={t} reload={d.reload} /> : <pre>{t.body}</pre>}</div></details>))}
      </Section>
    </div>
  );
}

export default function FollowupsPage() {
  return <Shell title="Follow-up messages"><View /></Shell>;
}

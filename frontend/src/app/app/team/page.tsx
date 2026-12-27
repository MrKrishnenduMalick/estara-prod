"use client";

import { useState } from "react";
import Shell, { can, useMe } from "@/components/Shell";
import { Badge, ErrorBox, Loading, Msg, useAction, useLoad } from "@/components/ui";
import { api } from "@/lib/api";
import type { Member } from "@/lib/dash";
import { ago } from "@/lib/format";

function AddMember({ done }: { done: () => void }) {
  const auth = useLoad<{ mode: string }>("/api/auth/config");
  const local = auth.data?.mode === "local";
  const [f, setF] = useState({ full_name: "", email: "", role: "agent", password: "", cities: "", title: "" });
  const [err, setErr] = useState<string | null>(null);
  async function save(e: React.FormEvent) {
    e.preventDefault(); setErr(null);
    try {
      await api("/api/team", { method: "POST", json: { ...f, password: local ? f.password : null, cities: f.cities.split(",").map((c) => c.trim()).filter(Boolean), title: f.title || null } });
      done();
    } catch (x) { setErr((x as Error).message); }
  }
  return (
    <form className="card filters" onSubmit={save}>
      <div className="field"><label htmlFor="n">Name</label><input id="n" required value={f.full_name} onChange={(e) => setF({ ...f, full_name: e.target.value })} /></div>
      <div className="field"><label htmlFor="e">Email</label><input id="e" type="email" required value={f.email} onChange={(e) => setF({ ...f, email: e.target.value })} /></div>
      <div className="field"><label htmlFor="r">Role</label><select id="r" value={f.role} onChange={(e) => setF({ ...f, role: e.target.value })}>
        <option value="agent">Sales agent</option><option value="manager">Sales manager</option><option value="admin">Administrator</option><option value="viewer">Viewer (looks only)</option></select></div>
      <div className="field"><label htmlFor="c">Cities (comma separated)</label><input id="c" value={f.cities} onChange={(e) => setF({ ...f, cities: e.target.value })} /></div>
      {local && <div className="field"><label htmlFor="p">First password (12+ characters)</label><input id="p" type="password" autoComplete="new-password" minLength={12} required value={f.password} onChange={(e) => setF({ ...f, password: e.target.value })} /></div>}
      {!local && <p className="small muted" style={{ gridColumn: "1 / -1" }}>Also invite this address in Supabase (Authentication &gt; Users &gt; Invite user), so they can choose a password.</p>}
      <button className="btn primary">Add member</button>
      {err && <p className="notice bad small" style={{ gridColumn: "1 / -1" }}>{err}</p>}
    </form>
  );
}

function Team() {
  const me = useMe();
  const t = useLoad<Member[]>("/api/team");
  const [adding, setAdding] = useState(false);
  const manage = can(me, "team.manage");
  const a = useAction();
  const patch = (m: Member, json: Record<string, unknown>, done: string) =>
    a.run(m.id, () => api(`/api/team/${m.id}`, { method: "PATCH", json }), done).then(t.reload);
  if (t.error) return <ErrorBox error={t.error} retry={t.reload} />;
  if (!t.data) return <Loading />;
  return (
    <div className="stack">
      {manage && <div className="row"><button className="btn" onClick={() => setAdding(!adding)}>{adding ? "Close" : "Add a team member"}</button></div>}
      {adding && <AddMember done={() => { setAdding(false); t.reload(); }} />}
      <Msg m={a.msg} />
      <p className="small muted">New leads go to the agent who covers the buyer&apos;s city, then to whoever has the fewest open leads.</p>
      <div className="table-wrap"><table>
        <thead><tr><th>Name</th><th>Role</th><th>Cities</th><th>Open leads</th><th>Hot</th><th>Visits ahead</th><th>Visits done</th><th>Open follow-ups</th><th>Last sign-in</th><th /></tr></thead>
        <tbody>{t.data.map((m) => (
          <tr key={m.id} style={{ opacity: m.active ? 1 : 0.55 }}>
            <td><div style={{ fontWeight: 600 }}>{m.name}</div><div className="tiny muted">{m.title || m.email}</div></td>
            <td>{manage && m.id !== me?.id ? <select aria-label={`Role of ${m.name}`} value={m.role} disabled={!!a.busy} style={{ minWidth: 140 }} onChange={(e) => patch(m, { role: e.target.value }, "Role changed. They need to sign in again.")}><option value="agent">Sales agent</option><option value="manager">Sales manager</option><option value="admin">Administrator</option><option value="viewer">Viewer (looks only)</option></select> : <Badge>{m.role_label}</Badge>}</td>
            <td className="wrap small">{m.cities.join(", ") || "All"}</td>
            <td className="num">{m.open_leads}</td><td className="num">{m.hot_leads}</td>
            <td className="num">{m.upcoming_visits}</td><td className="num">{m.completed_visits}</td><td className="num">{m.open_tasks}</td>
            <td className="small muted">{ago(m.last_login_at)}</td>
            <td style={{ whiteSpace: "nowrap" }}>{manage && m.id !== me?.id && <>
              <button className="btn small" disabled={!!a.busy} onClick={() => patch(m, { active: !m.active }, m.active ? `${m.name} can no longer sign in.` : `${m.name} can sign in again.`)}>{m.active ? "Turn off" : "Turn on"}</button>
              {m.two_step && <button className="btn small" disabled={!!a.busy} onClick={() => { if (window.confirm(`Reset two-step sign-in for ${m.name}? Do this only if they lost their authenticator.`)) patch(m, { reset_two_step: true }, `${m.name} sets it up again at the next sign-in.`); }}>Reset two-step</button>}</>}</td>
          </tr>))}</tbody>
      </table></div>
    </div>
  );
}

export default function TeamPage() {
  return <Shell title="Team"><Team /></Shell>;
}

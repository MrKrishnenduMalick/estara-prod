"use client";

import { useState } from "react";
import Shell from "@/components/Shell";
import { Empty, ErrorBox, Loading, useLoad } from "@/components/ui";
import { api, qs } from "@/lib/api";
import { label, when } from "@/lib/format";

type Row = { at: string; actor: string; action: string; entity: string | null; entity_id: string | null; detail: Record<string, unknown>; ip: string | null };
const KINDS: [string, string][] = [["", "Everything"], ["auth", "Sign-ins"], ["recording", "Recordings"], ["visit", "Site visits"], ["llm", "API keys and models"], ["integration", "Integrations"], ["dograh", "Phone agent"], ["workspace", "Company settings"], ["team", "Team"], ["inventory", "Inventory checks"], ["property", "Units"], ["consent", "Permissions"], ["deal", "Deals"]];
const WORDS: Record<string, string> = { "auth.login": "Signed in", "auth.sign_out_everywhere": "Signed out everywhere", "auth.two_step_on": "Turned on two-step sign-in", "recording.play": "Played a recording",
  "recording.download": "Downloaded a recording", "recording.delete": "Deleted a recording", "llm_key.add": "Added an API key", "llm_key.rotate": "Replaced an API key", "llm_key.remove": "Removed an API key",
  "llm_key.update": "Changed an API key", "llm_key.order": "Reordered API keys", "llm_routing.update": "Changed which model answers", "integration.save": "Saved a connection", "integration.disconnect": "Disconnected a service",
  "dograh.setup": "Set up the phone agent", "dograh.token": "Made a new access token", "inventory.verify": "Confirmed units", "workspace.settings": "Changed company settings", "workspace.activate": "Went live", "setup.sign_off": "Signed off a check" };
const show = (d: Record<string, unknown>) => Object.entries(d || {}).filter(([, v]) => v !== null).map(([k, v]) => `${k.replace(/_/g, " ")}: ${typeof v === "object" ? JSON.stringify(v) : String(v)}`).join("; ");

function Audit() {
  const [kind, setKind] = useState("");
  const [more, setMore] = useState<Row[]>([]);
  const r = useLoad<Row[]>(`/api/audit${qs({ action: kind, limit: 100 })}`);
  const rows = [...(r.data || []), ...more];
  return (
    <div className="stack">
      <div className="row"><label htmlFor="k" style={{ margin: 0 }}>Show</label><select id="k" style={{ maxWidth: 240 }} value={kind} onChange={(e) => { setKind(e.target.value); setMore([]); }}>{KINDS.map(([k, t]) => <option key={k} value={k}>{t}</option>)}</select></div>
      {r.error ? <ErrorBox error={r.error} retry={r.reload} /> : !r.data ? <Loading rows={8} /> : rows.length === 0 ? <Empty>Nothing recorded.</Empty> : <>
        <div className="table-wrap"><table><thead><tr><th>When</th><th>Who</th><th>What</th><th>Details</th><th>Address</th></tr></thead>
          <tbody>{rows.map((x, i) => <tr key={i}><td className="small" style={{ whiteSpace: "nowrap" }}>{when(x.at)}</td><td className="small">{x.actor}</td><td>{WORDS[x.action] || label(x.action.replace(/\./g, " "))}</td><td className="wrap tiny">{show(x.detail)}</td><td className="tiny muted">{x.ip || "—"}</td></tr>)}</tbody></table></div>
        <button className="btn" onClick={async () => setMore([...more, ...await api<Row[]>(`/api/audit${qs({ action: kind, limit: 100, before: rows[rows.length - 1].at })}`)])}>Show older</button></>}
    </div>
  );
}

export default function AuditPage() {
  return <Shell title="Audit log"><Audit /></Shell>;
}

"use client";

import Link from "next/link";
import { useState } from "react";
import Shell from "@/components/Shell";
import { Section } from "@/components/Intel";
import { Badge, Dialog, ErrorBox, Loading, Msg, State, useAction, useLoad } from "@/components/ui";
import { api } from "@/lib/api";
import { ago, when } from "@/lib/format";

type Field = { key: string; label: string; secret: boolean; required: boolean; help: string; placeholder: string; advanced: boolean; options: string[]; value: string | null; saved: string | null };
type Service = { key: string; name: string; group: string; purpose: string; required: boolean; for_this_market: boolean; docs: string; managed: string | null; help: string[];
  state: string; detail: string | null; latency_ms: number | null; last_checked_at: string | null; last_ok_at: string | null; fields: Field[] };
type Status = { tokens: Record<string, { ends_in: string; created_at: string; last_used_at: string | null } | null>; workflow_id: string | null;
  tools: { name: string; purpose: string; calls: number; errors: number; median_ms: number | null; p95_ms: number | null; last_at: string | null }[]; last_call_at: string | null;
  waiting_reports: { id: string; call: string; status: string; attempts: number; error: string | null; received_at: string }[] };

const GROUPS: [string, string][] = [["Voice", "What the agent needs to talk"], ["Telephone", "Connect the one that owns your number"], ["Platform", "Set on the server by your administrator"], ["Messages", "Optional: follow-ups that customers asked for"]];

function Form({ s, saved }: { s: Service; saved: () => void }) {
  const a = useAction();
  const [v, setV] = useState<Record<string, string>>(Object.fromEntries(s.fields.filter((f) => !f.secret).map((f) => [f.key, f.value || ""])));
  const input = (f: Field) => (
    <div className="field" key={f.key}>
      <label htmlFor={`${s.key}-${f.key}`}>{f.label}{!f.required && <span className="muted"> (optional)</span>}</label>
      {f.options.length > 0 ? (
        <select id={`${s.key}-${f.key}`} value={v[f.key] || ""} onChange={(e) => setV({ ...v, [f.key]: e.target.value })}><option value="">{f.required ? "Choose" : "Default"}</option>{f.options.map((o) => <option key={o}>{o}</option>)}</select>
      ) : (
        <input id={`${s.key}-${f.key}`} type={f.secret ? "password" : "text"} autoComplete="off" spellCheck={false} required={f.required && !f.saved}
          placeholder={f.secret && f.saved ? `Saved: ${f.saved}. Leave empty to keep it` : f.placeholder} value={v[f.key] || ""} onChange={(e) => setV({ ...v, [f.key]: e.target.value })} />
      )}
      {f.help && <div className="tiny muted" style={{ marginTop: 4 }}>{f.help}</div>}
    </div>
  );
  const plain = s.fields.filter((f) => !f.advanced), advanced = s.fields.filter((f) => f.advanced);
  return (
    <form className="stack" autoComplete="off" onSubmit={async (e) => { e.preventDefault();
      const r = await a.run("save", () => api<Service>(`/api/integrations/${s.key}`, { method: "PUT", json: { values: v } }));
      if (r) { a.setMsg({ ok: ["healthy", "connected"].includes(r.state), text: r.detail || "Saved" }); setV({ ...v, ...Object.fromEntries(s.fields.filter((f) => f.secret).map((f) => [f.key, ""])) }); saved(); } }}>
      {plain.map(input)}
      {advanced.length > 0 && <details><summary>Advanced</summary><div className="stack" style={{ paddingTop: 12 }}>{advanced.map(input)}</div></details>}
      <div className="row"><button className="btn primary" disabled={!!a.busy}>{a.busy ? "Checking…" : "Save and test"}</button>{s.docs && <a className="small" href={s.docs} target="_blank" rel="noreferrer">Where do I find this?</a>}</div>
      <Msg m={a.msg} />
      <p className="tiny muted">Keys are encrypted on the server and never shown again.</p>
    </form>
  );
}

function Card({ s, reload }: { s: Service; reload: () => void }) {
  const a = useAction();
  const [open, setOpen] = useState(false);
  const bad = ["degraded", "authentication_failed", "quota_exhausted", "temporarily_unavailable", "configuration_required"].includes(s.state);
  return (
    <section className="card stack-s">
      <div className="between"><h3>{s.name}</h3><State s={s.state} /></div>
      <p className="small" style={{ color: "var(--ink-2)" }}>{s.purpose}</p>
      {s.detail && <p className="small" style={{ color: bad ? "var(--danger)" : undefined }}>{s.detail}</p>}
      {bad && s.help.map((h) => <p key={h} className="tiny muted">{h}</p>)}
      {s.last_checked_at && <p className="tiny muted">Tested {ago(s.last_checked_at)}{s.latency_ms != null ? `, answered in ${s.latency_ms} ms` : ""}{!["healthy", "connected"].includes(s.state) && s.last_ok_at ? `. Last worked ${when(s.last_ok_at)}` : ""}</p>}
      {s.managed && <p className="tiny muted">{s.managed}</p>}
      <div className="row">
        {!s.managed && <button className={`btn small ${s.state === "not_configured" ? "primary" : ""}`} onClick={() => setOpen(true)}>{s.state === "not_configured" ? "Connect" : "Edit"}</button>}
        {(s.managed || s.state !== "not_configured") && <button className="btn small" disabled={!!a.busy} onClick={() => a.run("test", () => api(`/api/integrations/${s.key}/test`, { method: "POST" })).then(reload)}>{a.busy === "test" ? "Testing…" : "Test"}</button>}
        {!s.managed && s.state !== "not_configured" && <button className="btn small ghost danger" disabled={!!a.busy} onClick={() => { if (window.confirm(`Disconnect ${s.name}? Its saved keys are deleted.`)) a.run("del", () => api(`/api/integrations/${s.key}`, { method: "DELETE" })).then(reload); }}>Disconnect</button>}
      </div>
      <Msg m={a.msg} />
      {open && <Dialog title={s.name} onClose={() => setOpen(false)}><Form s={s} saved={reload} />{s.help.length > 0 && <div className="stack-s"><h3>If it does not connect</h3>{s.help.map((h) => <p key={h} className="small muted">{h}</p>)}</div>}</Dialog>}
    </section>
  );
}

function DograhPanel({ s, reload }: { s: Service; reload: () => void }) {
  const st = useLoad<Status>("/api/integrations/dograh/status");
  const a = useAction();
  const [token, setToken] = useState<{ kind: string; token: string } | null>(null);
  const [steps, setSteps] = useState<{ step: string; detail: string }[] | null>(null);
  const connected = s.state !== "not_configured";
  const setup = (with_models: boolean) => a.run("setup", async () => {
    const r = await api<{ steps: { step: string; detail: string }[]; next: string; service: Service }>("/api/integrations/dograh/setup", { method: "POST", json: { with_models } });
    setSteps(r.steps); return r;
  }, (r) => r.next).then(() => { reload(); st.reload(); });
  const bundle = () => a.run("file", async () => {
    const url = URL.createObjectURL(new Blob([JSON.stringify(await api("/api/integrations/dograh/bundle"), null, 2)], { type: "application/json" }));
    const l = document.createElement("a"); l.href = url; l.download = "estara-dograh-setup.json"; l.click(); URL.revokeObjectURL(url);
  });
  return (
    <Section title="The phone agent in Dograh" hint={<State s={s.state} />}>
      <p className="small">ESTARA creates the agent in your Dograh: its instructions, eight lookups, voice, and the report it sends after each call. Run it again after you change the greeting, the voice, a key or your public address.</p>
      <div className="row">
        <button className="btn primary" disabled={!connected || !!a.busy} onClick={() => setup(true)}>{a.busy === "setup" ? "Setting up…" : st.data?.workflow_id ? "Set up the agent again" : "Set up the agent"}</button>
        {!connected && <span className="small muted">Connect Dograh, Deepgram and Rumik, and <Link href="/app/keys/">add two Groq keys (primary and fallback)</Link> first.</span>}
      </div>
      <Msg m={a.msg} />
      {steps && <ul className="small" style={{ margin: 0, paddingLeft: 18 }}>{steps.map((x) => <li key={x.step}>{x.step}: {x.detail || "done"}</li>)}</ul>}
      {st.data && st.data.waiting_reports.length > 0 && (
        <div className="stack-s"><h3>Finished calls that could not be processed</h3>{st.data.waiting_reports.map((w) => (
          <div key={w.id} className="between small"><span>Call {w.call}: {w.error || "waiting"} <span className="muted">({w.attempts} tries)</span></span>
            <button className="btn small" disabled={!!a.busy} onClick={() => a.run(w.id, () => api(`/api/integrations/dograh/reports/${w.id}/retry`, { method: "POST" })).then(st.reload)}>Try again</button></div>))}</div>
      )}
      <details><summary>Lookups, tokens and manual setup</summary>
        <div className="stack" style={{ paddingTop: 12 }}>
          <div className="table-wrap"><table><thead><tr><th>Lookup</th><th>Used</th><th>Failed</th><th>Usual time</th><th>Slowest 5%</th><th>Last used</th></tr></thead>
            <tbody>{st.data?.tools.map((t) => <tr key={t.name}><td title={t.purpose}><code>{t.name}</code></td><td className="num">{t.calls}</td><td className="num">{t.errors}</td>
              <td className="num">{t.median_ms != null ? `${t.median_ms} ms` : "—"}</td><td className="num">{t.p95_ms != null ? `${t.p95_ms} ms` : "—"}</td><td className="small">{ago(t.last_at)}</td></tr>)}</tbody></table></div>
          <p className="small">Access tokens: {(["dograh", "tts"] as const).map((k) => { const t = st.data?.tokens[k]; return <span key={k} style={{ marginRight: 12 }}>{k === "dograh" ? "lookups" : "voice"} {t ? <>ends in <code>{t.ends_in}</code>, last used {ago(t.last_used_at)}</> : "none yet"}</span>; })}</p>
          <p className="small muted">Setup creates these tokens itself. Only if you build the agent in Dograh by hand:</p>
          <div className="row"><button className="btn small" disabled={!!a.busy} onClick={bundle}>Download the setup file</button>
            {([["dograh", "New lookup token"], ["tts", "New voice token"]] as const).map(([k, t]) => <button key={k} className="btn small" disabled={!!a.busy} onClick={() => {
              if (window.confirm("The current token stops working at once. Continue?")) a.run(k, () => api<{ token: string }>("/api/integrations/dograh/token", { method: "POST", json: { kind: k } })).then((r) => { if (r) { setToken({ kind: k, token: r.token }); st.reload(); } });
            }}>{t}</button>)}
            <button className="btn small" disabled={!connected || !!a.busy} onClick={() => setup(false)}>Set up without voice models</button></div>
        </div></details>
      {token && <Dialog title="Copy this token now" onClose={() => setToken(null)}><p className="small">It is shown once. In Dograh, save it as a Bearer credential{token.kind === "tts" ? " for the voice connection" : " named ESTARA"}.</p>
        <input readOnly aria-label="Token" value={token.token} onFocus={(e) => e.target.select()} style={{ fontFamily: "ui-monospace, monospace" }} /></Dialog>}
      <p className="tiny muted">Dograh keeps its own copy of each call. If your company does not record calls, start Dograh with ENABLE_CALL_RECORDING_UPLOAD=false.</p>
    </Section>
  );
}

function Integrations() {
  const r = useLoad<{ market: string; services: Service[] }>("/api/integrations");
  if (r.error) return <ErrorBox error={r.error} retry={r.reload} />;
  if (!r.data) return <Loading rows={8} />;
  const list = r.data.services, dograh = list.find((s) => s.key === "dograh")!;
  return (
    <div className="stack">
      <DograhPanel s={dograh} reload={r.reload} />
      {GROUPS.map(([g, hint]) => {
        const mine = list.filter((s) => s.group === g && (s.for_this_market || s.state !== "not_configured")), other = list.filter((s) => s.group === g && !mine.includes(s));
        return (
          <section key={g} className="stack-s"><div className="between"><h2>{g}</h2><span className="small muted">{hint}</span></div>
            <div className="grid g3" style={{ alignItems: "stretch" }}>{mine.map((s) => <Card key={s.key} s={s} reload={r.reload} />)}
              {g === "Voice" && <section className="card stack-s"><div className="between"><h3>Groq voice models</h3><Badge>Language models</Badge></div><p className="small" style={{ color: "var(--ink-2)" }}>Groq handles the agent&apos;s live-call responses. Add a primary key and a separate fallback key.</p><div><Link className="btn small" href="/app/keys/">Manage API keys</Link></div></section>}</div>
            {other.length > 0 && <p className="tiny muted">Not used in your country: {other.map((s) => s.name).join(", ")}.</p>}
          </section>);
      })}
    </div>
  );
}

export default function IntegrationsPage() {
  return <Shell title="Integrations"><Integrations /></Shell>;
}

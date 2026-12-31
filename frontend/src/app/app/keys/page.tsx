"use client";

import { useState } from "react";
import Shell from "@/components/Shell";
import { Section } from "@/components/Intel";
import { Badge, Dialog, ErrorBox, Loading, Msg, State, useAction, useLoad } from "@/components/ui";
import { api } from "@/lib/api";
import { ago, label, when } from "@/lib/format";

type Key = { id: string; provider: string; name: string; masked: string; enabled: boolean; priority: number; model: string | null; base_url: string | null; quota_group: string | null; health: string;
  resting_until: string | null; last_success_at: string | null; last_failure_at: string | null; last_error_class: string | null; last_error: string | null; success_count: number; failure_count: number; rotated_at: string | null };
type Provider = { key: string; name: string; key_hint: string; docs: string; needs_address: boolean; suggested_models: string[]; state: string; keys: number; usable: number };
type Route = { provider: string; model: string };
type Data = { providers: Provider[]; keys: Key[]; routing: { routes: Route[]; timeout_seconds: number; deadline_seconds: number; max_attempts: number; locked_default: boolean; warnings: { provider: string; model: string; message: string }[] };
  last_7_days: { provider: string | null; model: string | null; status: string; requests: number; median_ms: number | null }[] };
type Test = { ok: boolean; message?: string; problem?: string };
type Trace = { id: string; task: string; status: string; provider: string | null; model: string | null; attempts: { provider: string; model: string; key?: string; class: string | null; ms?: number }[]; ms: number | null; error: string | null; at: string };

const tested = (t: Test) => (t.ok ? "The key works." : `Saved, but the test failed: ${t.message || label(t.problem)}`);

function Add({ p, done }: { p: Provider; done: () => void }) {
  const a = useAction();
  const [f, setF] = useState({ name: "", secret: "", quota_group: "", model: "", base_url: "" });
  return (
    <form className="stack" autoComplete="off" onSubmit={async (e) => { e.preventDefault();
      const r = await a.run("add", () => api<{ test: Test }>("/api/llm/keys", { method: "POST", json: { provider: p.key, name: f.name, secret: f.secret, quota_group: f.quota_group || null, model: f.model || null, base_url: f.base_url || null } }));
      if (r) { a.setMsg({ ok: r.test.ok, text: tested(r.test) }); setF({ name: "", secret: "", quota_group: f.quota_group, model: f.model, base_url: f.base_url }); done(); } }}>
      <div className="field"><label htmlFor="kn">Name</label><input id="kn" required maxLength={80} placeholder="For example: Sales account" value={f.name} onChange={(e) => setF({ ...f, name: e.target.value })} /></div>
      <div className="field"><label htmlFor="kv">API key</label><input id="kv" type="password" required minLength={8} placeholder={p.key_hint} value={f.secret} onChange={(e) => setF({ ...f, secret: e.target.value })} /></div>
      {p.needs_address && <><div className="field"><label htmlFor="ku">Address</label><input id="ku" type="url" required placeholder="https://" value={f.base_url} onChange={(e) => setF({ ...f, base_url: e.target.value })} /></div>
        <div className="field"><label htmlFor="km">Model</label><input id="km" required value={f.model} onChange={(e) => setF({ ...f, model: e.target.value })} /></div></>}
      <details><summary>This key shares a limit with another key</summary><div className="field" style={{ paddingTop: 10 }}><label htmlFor="kq">Account or project name</label><input id="kq" value={f.quota_group} onChange={(e) => setF({ ...f, quota_group: e.target.value })} />
        <p className="tiny muted" style={{ marginTop: 4 }}>Keys from one provider account usually share one limit. Give them the same name here and ESTARA rests them together instead of trying each.</p></div></details>
      <button className="btn primary" disabled={!!a.busy}>{a.busy ? "Checking…" : "Save and test"}</button>
      <Msg m={a.msg} />
      <p className="tiny muted">The key is encrypted and never shown again. You can add as many as you like, one after another.</p>
    </form>
  );
}

function Rotate({ k, done }: { k: Key; done: () => void }) {
  const a = useAction();
  const [secret, setSecret] = useState("");
  return (
    <form className="stack" onSubmit={async (e) => { e.preventDefault();
      const r = await a.run("r", () => api<{ test: Test }>(`/api/llm/keys/${k.id}/rotate`, { method: "POST", json: { secret } }));
      if (r) { a.setMsg({ ok: r.test.ok, text: tested(r.test) }); setSecret(""); done(); } }}>
      <p className="small">The new key takes over from {k.masked} at once, with the same name and place in the order.</p>
      <div className="field"><label htmlFor="rs">New API key</label><input id="rs" type="password" required minLength={8} autoComplete="off" value={secret} onChange={(e) => setSecret(e.target.value)} /></div>
      <button className="btn primary" disabled={!!a.busy}>Replace and test</button><Msg m={a.msg} /></form>
  );
}

function ProviderCard({ p, keys, reload }: { p: Provider; keys: Key[]; reload: () => void }) {
  const a = useAction();
  const [dialog, setDialog] = useState<"add" | Key | null>(null);
  const move = (i: number, by: number) => {
    const ids = keys.map((k) => k.id); const [x] = ids.splice(i, 1); ids.splice(i + by, 0, x);
    a.run("order", () => api("/api/llm/keys/order", { method: "PUT", json: { ids } })).then(reload);
  };
  return (
    <Section title={p.name} hint={<State s={p.state} />}>
      {keys.length === 0 ? <p className="small muted">No keys yet.</p> : <>
        <p className="small muted">{p.usable} of {p.keys} can be used now. The first is tried first; when it is limited or fails, the next takes over.</p>
        <div className="table-wrap"><table className="rows"><thead><tr><th>Order</th><th>Key</th><th>Health</th><th>Last worked</th><th>Last problem</th><th /></tr></thead>
          <tbody>{keys.map((k, i) => (
            <tr key={k.id} style={{ opacity: k.enabled ? 1 : 0.6 }}>
              <td style={{ whiteSpace: "nowrap" }}><span className="num">{i + 1}</span> <button className="btn small ghost" aria-label={`Move ${k.name} up`} disabled={i === 0 || !!a.busy} onClick={() => move(i, -1)}>↑</button><button className="btn small ghost" aria-label={`Move ${k.name} down`} disabled={i === keys.length - 1 || !!a.busy} onClick={() => move(i, 1)}>↓</button></td>
              <td className="wrap"><div style={{ fontWeight: 600 }}>{k.name}</div><code className="tiny muted">{k.masked}</code>{k.quota_group && <div className="tiny muted">Shares the limit of {k.quota_group}</div>}{k.model && <div className="tiny muted">Only for {k.model}</div>}</td>
              <td>{k.enabled ? <State s={k.health} /> : <Badge>Off</Badge>}{k.resting_until && <div className="tiny muted">Tried again {when(k.resting_until)}</div>}</td>
              <td className="small">{ago(k.last_success_at)}</td><td className="wrap small">{k.last_error ? <>{k.last_error}<div className="tiny muted">{ago(k.last_failure_at)}</div></> : "—"}</td>
              <td style={{ whiteSpace: "nowrap", textAlign: "right" }}>
                <button className="btn small" disabled={!!a.busy} onClick={() => a.run(k.id, () => api<{ test: Test }>(`/api/llm/keys/${k.id}/test`, { method: "POST" }), (r) => `${k.name}: ${r.test.ok ? "works" : r.test.message}`).then(reload)}>{a.busy === k.id ? "Testing…" : "Test"}</button>
                <button className="btn small" disabled={!!a.busy} onClick={() => a.run("t", () => api(`/api/llm/keys/${k.id}`, { method: "PATCH", json: { enabled: !k.enabled } })).then(reload)}>{k.enabled ? "Turn off" : "Turn on"}</button>
                <button className="btn small" onClick={() => setDialog(k)}>Replace</button>
                <button className="btn small danger" disabled={!!a.busy} onClick={() => { if (window.confirm(`Remove ${k.name}? The saved key is destroyed.`)) a.run("d", () => api(`/api/llm/keys/${k.id}`, { method: "DELETE" })).then(reload); }}>Remove</button></td>
            </tr>))}</tbody></table></div></>}
      <Msg m={a.msg} />
      <div className="row"><button className="btn primary small" onClick={() => setDialog("add")}>Add a key</button>{p.docs && <a className="small" href={p.docs} target="_blank" rel="noreferrer">Get a key from {p.name}</a>}</div>
      {dialog && <Dialog title={dialog === "add" ? `Add a ${p.name} key` : `Replace ${dialog.name}`} onClose={() => setDialog(null)}>{dialog === "add" ? <Add p={p} done={reload} /> : <Rotate k={dialog} done={reload} />}</Dialog>}
    </Section>
  );
}

function Routing({ d, reload }: { d: Data; reload: () => void }) {
  const a = useAction();
  const [routes, setRoutes] = useState<Route[]>(d.routing.routes);
  const [n, setN] = useState({ timeout_seconds: d.routing.timeout_seconds, deadline_seconds: d.routing.deadline_seconds, max_attempts: d.routing.max_attempts });
  const changed = JSON.stringify(routes) !== JSON.stringify(d.routing.routes);
  const set = (i: number, r: Partial<Route>) => setRoutes(routes.map((x, j) => (j === i ? { ...x, ...r } : x)));
  const save = () => {
    if (changed && !window.confirm("This changes the models your company approved. Your name and the change are recorded. Continue?")) return;
    a.run("save", () => api("/api/llm/routing", { method: "PUT", json: { routes, ...n, approve_change: changed } }), "Saved. Set up the agent again in Integrations so live calls use the change.").then(reload);
  };
  return (
    <Section title="Which model answers" hint={d.routing.locked_default ? "The approved models" : "Changed from the approved models"}>
      {d.routing.warnings.map((w) => <p key={w.model} className="notice warn small" role="alert"><strong>{w.model}:</strong> {w.message}</p>)}
      <p className="small muted">Tried in this order. Within a provider, keys are tried in the order above.</p>
      {routes.map((r, i) => (
        <div key={i} className="row model-row" style={{ flexWrap: "nowrap" }}>
          <span className="num small muted" style={{ width: 70, flex: "none" }}>{i ? "Backup" : "First"}</span>
          <select aria-label={`Provider ${i + 1}`} value={r.provider} style={{ maxWidth: 160 }} onChange={(e) => set(i, { provider: e.target.value, model: d.providers.find((p) => p.key === e.target.value)?.suggested_models[0] || "" })}>{d.providers.map((p) => <option key={p.key} value={p.key}>{p.name}</option>)}</select>
          <input aria-label={`Model ${i + 1}`} list={`models-${i}`} value={r.model} onChange={(e) => set(i, { model: e.target.value })} />
          <datalist id={`models-${i}`}>{d.providers.find((p) => p.key === r.provider)?.suggested_models.map((m) => <option key={m} value={m} />)}</datalist>
          <button className="btn small ghost" aria-label={`Remove ${r.model}`} disabled={routes.length === 1} onClick={() => setRoutes(routes.filter((_, j) => j !== i))}>Remove</button>
        </div>))}
      <div><button className="btn small" disabled={routes.length >= 8} onClick={() => setRoutes([...routes, { provider: "openai", model: d.providers.find((p) => p.key === "openai")?.suggested_models[0] || "" }])}>Add a backup</button></div>
      <details><summary>Time limits</summary><div className="grid g3" style={{ paddingTop: 12 }}>
        {([["timeout_seconds", "One attempt (seconds)"], ["deadline_seconds", "Whole request (seconds)"], ["max_attempts", "Most attempts"]] as const).map(([k, t]) => <div key={k} className="field"><label htmlFor={k}>{t}</label><input id={k} type="number" min={1} value={n[k]} onChange={(e) => setN({ ...n, [k]: Number(e.target.value) })} /></div>)}</div></details>
      <div className="row"><button className="btn primary" disabled={!!a.busy} onClick={save}>Save</button>
        <button className="btn" disabled={!!a.busy} onClick={() => a.run("try", () => api<{ ok: boolean; provider?: string; model?: string; message?: string; attempts?: unknown[] }>("/api/llm/try", { method: "POST" }),
          (r) => r.ok ? `${r.provider} answered with ${r.model}, after ${r.attempts?.length} attempt(s).` : `No answer: ${r.message}`).then(reload)}>{a.busy === "try" ? "Asking…" : "Try it now"}</button></div>
      <Msg m={a.msg} />
    </Section>
  );
}

function History() {
  const r = useLoad<Trace[]>("/api/llm/requests?limit=30");
  if (!r.data?.length) return <p className="small muted">No requests yet.</p>;
  return (
    <div className="table-wrap"><table><thead><tr><th>When</th><th>For</th><th>Answered by</th><th>What was tried</th><th>Time</th></tr></thead>
      <tbody>{r.data.map((x) => <tr key={x.id}><td className="small">{when(x.at)}</td><td>{label(x.task)}</td><td className="small">{x.status === "ok" || x.status === "done" ? x.model : <Badge tone="bad">{label(x.status)}</Badge>}</td>
        <td className="wrap tiny">{x.attempts.map((t) => `${t.key || t.provider}: ${t.class ? label(t.class).toLowerCase() : "answered"}`).join(", then ")}{x.error && <div style={{ color: "var(--danger)" }}>{x.error}</div>}</td><td className="num small">{x.ms != null ? `${x.ms} ms` : "—"}</td></tr>)}</tbody></table></div>
  );
}

function Keys() {
  const d = useLoad<Data>("/api/llm");
  const [all, setAll] = useState(false);
  if (d.error) return <ErrorBox error={d.error} retry={d.reload} />;
  if (!d.data) return <Loading rows={8} />;
  // One list with stable keys: a card must not be rebuilt (and lose its open dialog) when it gets its first key.
  const shown = d.data.providers.filter((p) => all || ["groq", "gemini"].includes(p.key) || p.keys > 0);
  const card = (p: Provider) => <ProviderCard key={p.key} p={p} keys={d.data!.keys.filter((k) => k.provider === p.key)} reload={d.reload} />;
  return (
    <div className="stack">
      {shown.map(card)}
      {shown.length < d.data.providers.length && <div><button className="btn" onClick={() => setAll(true)}>Use another provider</button></div>}
      <Routing key={JSON.stringify(d.data.routing)} d={d.data} reload={d.reload} />
      <details><summary>Recent requests</summary><div style={{ paddingTop: 12 }}><History /></div></details>
      <p className="tiny muted">Live calls run inside Dograh with your primary Groq key and backup Groq key. ESTARA uses every key above for reading finished calls and other work of its own.</p>
    </div>
  );
}

export default function KeysPage() {
  return <Shell title="API keys"><Keys /></Shell>;
}

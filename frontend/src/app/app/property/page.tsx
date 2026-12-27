"use client";

import { Suspense, useState } from "react";
import { useSearchParams } from "next/navigation";
import Shell, { can, useMe } from "@/components/Shell";
import PropertyDetail from "@/components/PropertyDetail";
import { ErrorBox, Loading, Msg, useAction, useLoad } from "@/components/ui";
import { api } from "@/lib/api";
import type { Detail } from "@/lib/types";
import { ago, label, when } from "@/lib/format";

const AVAIL = [["available", "Available"], ["limited", "Few units left"], ["on_hold", "On hold"], ["sold_out", "Sold out"]];

function Edit({ p, done }: { p: Detail; done: () => void }) {
  const [availability, setA] = useState(p.availability);
  const [price, setPrice] = useState(String(p.price));
  const [msg, setMsg] = useState<string | null>(null);
  async function save() {
    setMsg(null);
    try {
      await api(`/api/properties/${p.id}`, { method: "PATCH", json: { availability, price_amount: Number(price) } });
      setMsg("Saved and confirmed. The agent uses it on its next lookup."); done();
    } catch (e) { setMsg((e as Error).message); }
  }
  return (
    <div className="card tight filters">
      <div className="field"><label htmlFor="av">Availability</label>
        <select id="av" value={availability} onChange={(e) => setA(e.target.value)}>{AVAIL.map(([v, t]) => <option key={v} value={v}>{t}</option>)}</select></div>
      <div className="field"><label htmlFor="pr">Price ({p.currency})</label>
        <input id="pr" inputMode="decimal" value={price} onChange={(e) => setPrice(e.target.value.replace(/[^\d.]/g, ""))} /></div>
      <button className="btn primary" onClick={save}>Save changes</button>
      {msg && <p className="small" style={{ gridColumn: "1 / -1" }}>{msg}</p>}
    </div>
  );
}

function View() {
  const id = useSearchParams().get("id");
  const me = useMe();
  const p = useLoad<Detail>(id ? `/api/properties/${id}` : null);
  const h = useLoad<{ field: string; from: string | null; to: string | null; at: string }[]>(id ? `/api/properties/${id}/history` : null);
  const a = useAction();
  if (!id) return <ErrorBox error="No property was chosen." />;
  if (p.error) return <ErrorBox error={p.error} retry={p.reload} />;
  if (!p.data) return <Loading rows={8} />;
  const edit = can(me, "properties.write");
  return (
    <div className="stack">
      <div className={`notice small between ${p.data.availability_confirmed ? "" : "warn"}`}>
        <span>{p.data.availability_confirmed ? `Price and availability confirmed ${ago(p.data.verified_at)}.` : "Price and availability were not confirmed recently, so the agent does not offer this unit."}</span>
        {edit && <button className="btn small" disabled={!!a.busy} onClick={() => a.run("v", () => api("/api/properties/verify", { method: "POST", json: { ids: [p.data!.id] } })).then(p.reload)}>Confirm they are right today</button>}
      </div>
      <Msg m={a.msg} />
      <PropertyDetail p={p.data} staff actions={edit ? <Edit p={p.data} done={() => { p.reload(); h.reload(); }} /> : undefined} />
      <section className="card stack-s"><h2>Price and availability history</h2>
        {h.data?.length ? <div className="table-wrap"><table><tbody>{h.data.map((x, i) => <tr key={i}><td className="small">{when(x.at)}</td><td>{label(x.field)}</td><td className="wrap">{x.from ?? "—"} → {x.to ?? "—"}</td></tr>)}</tbody></table></div> : <p className="small muted">No changes recorded.</p>}</section>
    </div>
  );
}

export default function StaffProperty() {
  return <Shell title="Unit"><Suspense><View /></Suspense></Shell>;
}

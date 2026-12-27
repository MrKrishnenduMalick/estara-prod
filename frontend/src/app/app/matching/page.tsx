"use client";

import Link from "next/link";
import { useState } from "react";
import Shell from "@/components/Shell";
import { Badge, Msg, useAction, useLoad } from "@/components/ui";
import { api } from "@/lib/api";
import type { Facets, Rec } from "@/lib/types";

type Out = { results: Rec[]; relaxed: string[]; excluded?: { name: string; failed: string[] }[] };

function Matching() {
  const f = useLoad<Facets>("/api/properties/facets");
  const a = useAction();
  const [v, setV] = useState({ city: "", property_type: "", bedrooms: "", budget: "", currency: "AED", budget_type: "maximum" });
  const [out, setOut] = useState<Out | null>(null);
  const cities = f.data ? Object.values(f.data.countries).flat() : [];
  const go = (e: React.FormEvent) => { e.preventDefault(); a.run("go", async () => setOut(await api<Out>("/api/properties/recommend", { method: "POST", json: {
    city: v.city || null, property_type: v.property_type || null, bedrooms: v.bedrooms ? Number(v.bedrooms) : null,
    budget: v.budget ? Number(v.budget) : null, currency: v.budget ? v.currency : null, budget_type: v.budget ? v.budget_type : null } }))); };
  return (
    <div className="stack">
      <p className="small muted">The same matching the agent uses on calls. For a customer you already know, use Match properties now on their page.</p>
      <form className="card filters" onSubmit={go}>
        <div className="field"><label htmlFor="c">City</label><select id="c" required value={v.city} onChange={(e) => setV({ ...v, city: e.target.value })}><option value="">Choose</option>{cities.map((c) => <option key={c.city}>{c.city}</option>)}</select></div>
        <div className="field"><label htmlFor="t">Type</label><select id="t" value={v.property_type} onChange={(e) => setV({ ...v, property_type: e.target.value })}><option value="">Any</option>{f.data?.types.map((t) => <option key={t.value} value={t.value}>{t.label}</option>)}</select></div>
        <div className="field"><label htmlFor="b">Bedrooms</label><select id="b" value={v.bedrooms} onChange={(e) => setV({ ...v, bedrooms: e.target.value })}><option value="">Any</option>{[0, 1, 2, 3, 4, 5].map((n) => <option key={n} value={n}>{n || "Studio"}</option>)}</select></div>
        <div className="field"><label htmlFor="m">Budget</label><div className="row" style={{ gap: 6, flexWrap: "nowrap" }}><select aria-label="Currency" style={{ width: 84 }} value={v.currency} onChange={(e) => setV({ ...v, currency: e.target.value })}>{(f.data?.currencies || ["AED"]).map((c) => <option key={c}>{c}</option>)}</select>
          <input id="m" inputMode="numeric" value={v.budget} onChange={(e) => setV({ ...v, budget: e.target.value.replace(/[^\d]/g, "") })} /></div></div>
        <div className="field"><label htmlFor="bt">This budget is</label><select id="bt" value={v.budget_type} onChange={(e) => setV({ ...v, budget_type: e.target.value })}><option value="maximum">A strict limit</option><option value="flexible">Flexible</option></select></div>
        <button className="btn primary" disabled={!!a.busy}>{a.busy ? "Matching…" : "Find matches"}</button>
      </form>
      <Msg m={a.msg} />
      {out && (out.results.length === 0 ? <p className="notice">Nothing available meets all of this, and the agent would say so.</p> : <>
        {out.relaxed?.length > 0 && <p className="notice warn small">No exact match. These widen the {out.relaxed.join(" and ")}; on a call the agent says so and asks first.</p>}
        <div className="grid g3">{out.results.map((r) => (
          <div key={r.property_id} className="card stack-s"><Badge tone="warm">{r.label}</Badge><Link href={`/app/property/?id=${r.property_id}`} style={{ fontWeight: 650 }}>{r.name}</Link>
            <div className="small">{r.where}</div><div className="price num">{r.price}</div><div className="small">Fits: {r.why_it_fits.join(", ")}</div><div className="small muted">To know: {r.limitation}</div></div>))}</div></>)}
    </div>
  );
}

export default function MatchingPage() {
  return <Shell title="Property matching"><Matching /></Shell>;
}

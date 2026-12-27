"use client";

import Link from "next/link";
import { useState } from "react";
import Shell, { can, useMe } from "@/components/Shell";
import { Badge, Empty, ErrorBox, Loading, Msg, Pager, useAction, useLoad } from "@/components/ui";
import { api, qs } from "@/lib/api";
import { ago, day } from "@/lib/format";

type P = { id: string; name: string; developer: string | null; where: string; possession: string | null; registration: string | null; units: number; available: number;
  needs_confirming: number; price_from: string | null; last_confirmed: string | null; interested_buyers: number };

function Projects() {
  const me = useMe();
  const a = useAction();
  const [q, setQ] = useState("");
  const [page, setPage] = useState(1);
  const r = useLoad<{ total: number; size: number; stale_after_days: number; items: P[] }>(`/api/properties/projects${qs({ q, page })}`);
  return (
    <div className="stack">
      <form className="row" role="search" onSubmit={(e) => { e.preventDefault(); setQ(String(new FormData(e.currentTarget).get("q") || "").trim()); setPage(1); }}>
        <label htmlFor="q" className="sr-only">Project or city</label><input id="q" name="q" type="search" placeholder="Project, area or city" style={{ maxWidth: 360 }} /><button className="btn">Search</button></form>
      <Msg m={a.msg} />
      {r.error ? <ErrorBox error={r.error} retry={r.reload} /> : !r.data ? <Loading /> : r.data.items.length === 0 ? <Empty>No projects yet. <Link href="/app/imports/">Import your inventory</Link>.</Empty> : <>
        <p className="small muted">The agent only offers units whose price and availability were confirmed in the last {r.data.stale_after_days} days.</p>
        <div className="table-wrap"><table className="rows"><thead><tr><th>Project</th><th>Units</th><th>From</th><th>Possession</th><th>Interested</th><th>Last confirmed</th><th /></tr></thead>
          <tbody>{r.data.items.map((p) => (
            <tr key={p.id}><td className="wrap"><Link href={`/app/properties/?project_id=${p.id}`} style={{ fontWeight: 600 }}>{p.name}</Link><div className="tiny muted">{p.where}{p.developer ? `. ${p.developer}` : ""}{p.registration ? `. ${p.registration}` : ""}</div></td>
              <td className="small">{p.available} of {p.units} available</td><td className="num">{p.price_from || "—"}</td><td className="small">{day(p.possession)}</td><td className="num">{p.interested_buyers}</td>
              <td className="small">{p.needs_confirming > 0 ? <Badge tone="bad">{p.needs_confirming} need confirming</Badge> : ago(p.last_confirmed)}</td>
              <td>{can(me, "properties.write") && <button className="btn small" disabled={!!a.busy} onClick={() => { if (window.confirm(`Confirm that every price and availability in ${p.name} is right today?`))
                a.run(p.id, () => api<{ verified: number }>("/api/properties/verify", { method: "POST", json: { project_id: p.id } }), (x) => `${x.verified} units confirmed.`).then(r.reload); }}>Confirm all units</button>}</td></tr>))}</tbody></table></div>
        <Pager page={page} total={r.data.total} size={r.data.size} onPage={setPage} /></>}
    </div>
  );
}

export default function ProjectsPage() {
  return <Shell title="Projects"><Projects /></Shell>;
}

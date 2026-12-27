"use client";

import Link from "next/link";
import Shell, { can, useMe } from "@/components/Shell";
import { Empty, ErrorBox, Loading, Msg, useAction, useLoad } from "@/components/ui";
import { api } from "@/lib/api";
import { day } from "@/lib/format";
import type { Deal } from "@/lib/intel";

function Deals() {
  const me = useMe();
  const a = useAction();
  const d = useLoad<{ pipeline: string; stages: { key: string; label: string; outcome: string }[]; deals: Deal[] }>("/api/deals");
  if (d.error) return <ErrorBox error={d.error} retry={d.reload} />;
  if (!d.data) return <Loading />;
  const move = (x: Deal, stage: string) => {
    const lost = d.data!.stages.find((s) => s.key === stage)?.outcome === "lost";
    const why = lost ? window.prompt("Why was it lost? (optional)") : null;
    if (lost && why === null) return;
    a.run(x.id, () => api(`/api/deals/${x.id}`, { method: "PATCH", json: { stage, ...(why ? { lost_reason: why } : {}) } })).then(d.reload);
  };
  return (
    <div className="stack">
      <Msg m={a.msg} />
      {d.data.deals.length === 0 && <Empty>No deals yet. Open one from a customer&apos;s page when talks about buying begin.</Empty>}
      <div className="board">{d.data.stages.map((s) => {
        const list = d.data!.deals.filter((x) => x.stage === s.key);
        return (
          <section key={s.key} className="col" aria-label={s.label}>
            <div className="between small" style={{ fontWeight: 650 }}><span>{s.label}</span><span className="num muted">{list.length}</span></div>
            {list.map((x) => (
              <div key={x.id} className="col-card stack-s">
                <Link href={`/app/lead/?id=${x.lead_id}`} style={{ fontWeight: 600 }}>{x.title}</Link>
                <div className="small num">{x.amount_text || "No amount yet"}</div>
                <div className="tiny muted">{x.closed_at ? `Closed ${day(x.closed_at)}` : `Opened ${day(x.created_at)}`}{x.lost_reason ? `. ${x.lost_reason}` : ""}</div>
                {can(me, "deals.write") && <><label className="sr-only" htmlFor={x.id}>Stage of {x.title}</label>
                  <select id={x.id} value={x.stage} disabled={!!a.busy} onChange={(e) => move(x, e.target.value)}>{d.data!.stages.map((o) => <option key={o.key} value={o.key}>{o.label}</option>)}</select></>}
              </div>))}
          </section>);
      })}</div>
    </div>
  );
}

export default function DealsPage() {
  return <Shell title="Deals"><Deals /></Shell>;
}

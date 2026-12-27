"use client";

import Link from "next/link";
import { Suspense, useState } from "react";
import { usePathname, useRouter, useSearchParams } from "next/navigation";
import Shell, { can, useMe } from "@/components/Shell";
import { Dialog, Empty, ErrorBox, Loading, Msg, VISIT_LABEL, VisitStatus, useAction, useLoad } from "@/components/ui";
import { api, qs } from "@/lib/api";
import type { Visit } from "@/lib/dash";
import { when } from "@/lib/format";

function Move({ v, done }: { v: Visit; done: () => void }) {
  const slots = useLoad<{ slot_id: string; time: string }[]>(`/api/visits/slots/${v.property_id}`);
  const a = useAction();
  return (
    <div className="stack-s">
      <p className="small">{v.lead}, {v.property}. Now {v.when}.</p>
      {slots.error ? <ErrorBox error={slots.error} /> : !slots.data ? <Loading rows={2} /> : <div className="row">{slots.data.map((s) => (
        <button key={s.slot_id} className="btn small" disabled={!!a.busy} onClick={async () => {
          if (await a.run("m", () => api(`/api/visits/${v.id}`, { method: "PATCH", json: { slot_id: s.slot_id } }))) done(); }}>{s.time}</button>))}</div>}
      <Msg m={a.msg} />
    </div>
  );
}

function Visits() {
  const me = useMe();
  const router = useRouter(), path = usePathname();
  const status = useSearchParams().get("status") || "";
  const v = useLoad<Visit[]>(`/api/visits${qs({ status, days: 60 })}`);
  const a = useAction();
  const [move, setMove] = useState<Visit | null>(null);
  const set = (x: Visit, s: string, done: string) =>
    a.run(x.id, () => api(`/api/visits/${x.id}`, { method: "PATCH", json: { status: s } }), done).then(v.reload);
  const days = new Map<string, Visit[]>();
  (v.data || []).forEach((x) => {
    const d = new Date(x.scheduled_at || "").toLocaleDateString(undefined, { weekday: "long", day: "numeric", month: "long" });
    days.set(d, [...(days.get(d) || []), x]);
  });
  const confirm = can(me, "visits.confirm"), write = can(me, "visits.write");
  return (
    <div className="stack">
      <div className="row">
        {[["", "All"], ...Object.entries(VISIT_LABEL)].map(([k, t]) => (
          <button key={k} className={`btn small ${status === k ? "primary" : ""}`} aria-pressed={status === k} onClick={() => router.replace(`${path}${qs({ status: k })}`)}>{t}</button>
        ))}
      </div>
      <p className="small muted">The AI agent can only ask for a time. A visit is confirmed only when one of your team confirms it here.</p>
      <Msg m={a.msg} />
      {move && <Dialog title="Choose a new time" onClose={() => setMove(null)}><Move v={move} done={() => { setMove(null); v.reload(); }} /></Dialog>}
      {v.error ? <ErrorBox error={v.error} retry={v.reload} /> : !v.data ? <Loading /> : v.data.length === 0 ? <Empty>No visits here.</Empty> : (
        [...days.entries()].map(([d, list]) => (
          <section key={d} className="stack-s">
            <h3>{d}</h3>
            <div className="table-wrap"><table className="rows"><tbody>{list.map((x) => (
              <tr key={x.id}>
                <td className="num" style={{ width: 120 }}>{x.when.split(", ").pop()}</td>
                <td className="wrap"><Link href={`/app/lead/?id=${x.lead_id}`} style={{ fontWeight: 600 }}>{x.lead || "Unknown caller"}</Link><div className="tiny muted">{x.agent || "Nobody assigned"}</div></td>
                <td className="wrap small"><Link href={`/app/property/?id=${x.property_id}`}>{x.property}</Link><div className="tiny muted">{x.city}, local time</div></td>
                <td className="wrap"><VisitStatus s={x.status} />{x.new_time && <div className="small">Now wants {x.new_time}</div>}
                  {x.confirmed_by && <div className="tiny muted">By {x.confirmed_by}, {when(x.confirmed_at)}</div>}</td>
                <td style={{ textAlign: "right", whiteSpace: "nowrap" }}>
                  {confirm && ["requested", "reschedule_requested"].includes(x.status) && <button className="btn small primary" disabled={!!a.busy} onClick={() => set(x, "confirmed", `Confirmed for ${x.lead}.`)}>{x.new_time ? "Confirm the new time" : "Confirm"}</button>}
                  {confirm && x.status === "confirmed" && <><button className="btn small" disabled={!!a.busy} onClick={() => set(x, "completed", "Marked completed.")}>Completed</button><button className="btn small" disabled={!!a.busy} onClick={() => set(x, "no_show", "Marked as no-show.")}>No-show</button></>}
                  {write && ["requested", "reschedule_requested", "confirmed"].includes(x.status) && <><button className="btn small" disabled={!!a.busy} onClick={() => setMove(x)}>Move</button><button className="btn small danger" disabled={!!a.busy} onClick={() => set(x, "cancelled", "Cancelled.")}>Cancel</button></>}
                </td>
              </tr>))}</tbody></table></div>
          </section>
        ))
      )}
    </div>
  );
}

export default function VisitsPage() {
  return <Shell title="Site visits"><Suspense><Visits /></Suspense></Shell>;
}

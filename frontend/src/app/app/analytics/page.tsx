"use client";

import { useState } from "react";
import Shell from "@/components/Shell";
import { ErrorBox, Loading, Stat, useLoad } from "@/components/ui";
import type { Analytics } from "@/lib/dash";
import { duration, label, plural } from "@/lib/format";

function Bars({ rows, tone }: { rows: [string, number][]; tone?: string }) {
  const max = Math.max(1, ...rows.map(([, v]) => v));
  return (
    <div className="stack-s">
      {rows.map(([k, v]) => (
        <div key={k}>
          <div className="between small"><span>{k}</span><span className="num">{v}</span></div>
          <div className="bar" role="img" aria-label={`${k}: ${v}`}><span style={{ width: `${(v / max) * 100}%`, background: tone }} /></div>
        </div>
      ))}
    </div>
  );
}

/** Days without any are shown as gaps, not skipped. */
function everyDay(rows: { day: string; value: number }[]) {
  if (!rows.length) return rows;
  const have = new Map(rows.map((r) => [r.day, r.value])), out: typeof rows = [];
  const d = new Date(`${rows[0].day}T00:00:00Z`), end = rows[rows.length - 1].day;
  for (;;) {
    const day = d.toISOString().slice(0, 10);
    out.push({ day, value: have.get(day) || 0 });
    if (day >= end) return out;
    d.setUTCDate(d.getUTCDate() + 1);
  }
}

function Columns({ rows: given }: { rows: { day: string; value: number }[] }) {
  const rows = everyDay(given);
  if (!rows.length) return <p className="small muted">None in this period.</p>;
  const max = Math.max(1, ...rows.map((r) => r.value));
  const fmt = (d?: string) => (d ? new Date(d).toLocaleDateString(undefined, { day: "numeric", month: "short" }) : "");
  return (
    <div>
    <div role="img" aria-label={`Daily counts: ${rows.map((r) => `${r.day} ${r.value}`).join(", ")}`}
      style={{ display: "flex", alignItems: "flex-end", gap: 3, height: 140, borderBottom: "1px solid var(--line-2)" }}>
      {rows.map((r) => (
        <div key={r.day} title={`${r.day}: ${r.value}`} style={{ flex: 1, height: `${(r.value / max) * 100}%`, minHeight: r.value ? 2 : 0,
          background: "var(--verdigris)", borderRadius: "3px 3px 0 0" }} />
      ))}
    </div>
    <div className="between tiny muted" style={{ marginTop: 4 }}><span>{fmt(rows[0]?.day)}</span><span>peak {max}</span><span>{fmt(rows[rows.length - 1]?.day)}</span></div>
    </div>
  );
}

export default function AnalyticsPage() {
  const [days, setDays] = useState(30);
  const a = useLoad<Analytics>(`/api/analytics?days=${days}`);
  const k = a.data?.kpis;
  return (
    <Shell title="Analytics" actions={
      <div className="row">{[7, 30, 90].map((d) => <button key={d} className={`btn small ${days === d ? "primary" : ""}`} onClick={() => setDays(d)}>{d} days</button>)}</div>
    }>
      {a.error ? <ErrorBox error={a.error} retry={a.reload} /> : !a.data || !k ? <Loading rows={8} /> : (
        <div className="stack">
          <div className="grid g4">
            <Stat value={k.total_leads} label="Leads in total" hint={`${k.new_leads} new in this period`} />
            <Stat value={k.incoming_calls} label="Incoming calls" hint={`${k.answered_calls} answered, ${k.missed_calls} missed`} />
            <Stat value={k.visits_booked} label="Site visits asked for" hint={`${k.visits_confirmed} confirmed by staff`} />
            <Stat value={`${k.conversion_rate}%`} label="Converted" hint={plural(k.converted, "lead")} />
            <Stat value={`${k.qualification_rate}%`} label="Qualified" hint={`${k.qualified_new} of ${k.new_leads} new leads`} />
            <Stat value={a.data.matching.searches ? `${Math.round((a.data.matching.with_a_match / a.data.matching.searches) * 100)}%` : "—"} label="Searches with a match" hint={`${a.data.matching.searches} searches on calls`} />
            <Stat value={k.transfers_completed} label="Transfers to a person" hint={`${k.transfers_failed} did not connect, ${k.callbacks} callbacks`} />
            <Stat value={k.follow_ups_done} label="Follow-ups done" hint={`of ${k.follow_ups_created} created`} />
            <Stat value={a.data.claims.calls_flagged} label="Calls to correct" hint={`of ${a.data.claims.calls_checked} fact-checked`} />
            <Stat value={duration(k.avg_call_seconds)} label="Average call length" />
            <Stat value={a.data.tool_latency.median_ms != null ? `${a.data.tool_latency.median_ms} ms` : "—"} label="Usual lookup time" hint={a.data.tool_latency.p95_ms != null ? `Slowest 5%: ${a.data.tool_latency.p95_ms} ms` : undefined} />
            <Stat value={k.unanswered_questions} label="Questions nobody could answer" />
          </div>
          <p className="tiny muted">Counted from your records of the last {days} days. How far customers got covers every lead, and a customer can skip a step.</p>
          <div className="grid g2" style={{ alignItems: "start" }}>
            <section className="card"><h3 style={{ marginBottom: 12 }}>How far customers got</h3>
              <Bars rows={a.data.funnel.map((f) => [f.stage, f.count])} /></section>
            <section className="card"><h3 style={{ marginBottom: 12 }}>Concerns raised</h3>
              <Bars rows={Object.entries(a.data.objections).map(([x, v]) => [label(x), v])} /></section>
            <section className="card"><h3 style={{ marginBottom: 12 }}>Calls per day</h3>
              <Columns rows={a.data.calls_per_day.map((r) => ({ day: r.day, value: r.calls }))} /></section>
            <section className="card"><h3 style={{ marginBottom: 12 }}>New leads per day</h3>
              <Columns rows={a.data.leads_per_day.map((r) => ({ day: r.day, value: r.leads }))} /></section>
            <section className="card"><h3 style={{ marginBottom: 12 }}>Lead temperature</h3>
              <Bars rows={(["hot", "warm", "cold"] as const).map((t) => [t.toUpperCase(), a.data!.by_temperature[t] || 0])} /></section>
            <section className="card"><h3 style={{ marginBottom: 12 }}>Where leads came from</h3>
              <Bars rows={Object.entries(a.data.by_source).map(([x, v]) => [label(x), v])} /></section>
          </div>
        </div>
      )}
    </Shell>
  );
}

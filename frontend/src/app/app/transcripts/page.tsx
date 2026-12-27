"use client";

import Link from "next/link";
import { useState } from "react";
import Shell from "@/components/Shell";
import { Empty, ErrorBox, Loading, Pager, useLoad } from "@/components/ui";
import { qs } from "@/lib/api";
import { clock, when } from "@/lib/format";

type Row = { call_id: string; started_at: string; lead_id: string | null; lead: string | null; speaker: string; text: string; at_seconds: number | null };

function Marked({ text, q }: { text: string; q: string }) {
  const i = q ? text.toLowerCase().indexOf(q.toLowerCase()) : -1;
  if (i < 0) return <>{text}</>;
  return <>{text.slice(0, i)}<mark>{text.slice(i, i + q.length)}</mark>{text.slice(i + q.length)}</>;
}

export default function TranscriptsPage() {
  const [q, setQ] = useState("");
  const [page, setPage] = useState(1);
  const r = useLoad<{ total: number; size: number; items: Row[] }>(`/api/transcripts${qs({ q, page })}`);
  return (
    <Shell title="Transcripts">
      <div className="stack">
        <form className="row" role="search" onSubmit={(e) => { e.preventDefault(); setQ(String(new FormData(e.currentTarget).get("q") || "").trim()); setPage(1); }}>
          <label htmlFor="q" className="sr-only">Words to find</label>
          <input id="q" name="q" type="search" placeholder="Find words in every call, for example parking" style={{ maxWidth: 420 }} />
          <button className="btn primary">Search</button></form>
        {r.error ? <ErrorBox error={r.error} retry={r.reload} /> : !r.data ? <Loading /> : r.data.items.length === 0 ? <Empty>{q ? `Nobody said “${q}”.` : "No transcripts yet."}</Empty> : <>
          <p className="small muted">{r.data.total.toLocaleString()} {q ? "lines" : "calls"}</p>
          <div className="table-wrap"><table><thead><tr><th>Call</th><th>Customer</th><th>{q ? "What was said" : "How it opened"}</th></tr></thead>
            <tbody>{r.data.items.map((x, i) => (
              <tr key={i}><td className="small"><Link href={`/app/call/?id=${x.call_id}`}>{when(x.started_at)}</Link><div className="tiny muted">{clock(x.at_seconds)}</div></td>
                <td>{x.lead_id ? <Link href={`/app/lead/?id=${x.lead_id}`}>{x.lead || "Unknown caller"}</Link> : "Unknown caller"}</td>
                <td className="wrap small"><span className="muted">{q ? (x.speaker === "agent" ? "Agent: " : "Customer: ") : ""}</span><Marked text={x.text} q={q} /></td></tr>))}</tbody></table></div>
          <Pager page={page} total={r.data.total} size={r.data.size} onPage={setPage} /></>}
      </div>
    </Shell>
  );
}

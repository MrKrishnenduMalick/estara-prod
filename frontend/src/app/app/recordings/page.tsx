"use client";

import Link from "next/link";
import { useState } from "react";
import Shell, { can, useMe } from "@/components/Shell";
import { Badge, Empty, ErrorBox, Loading, Pager, useLoad } from "@/components/ui";
import { day, duration, label, when } from "@/lib/format";

type Row = { id: string; status: string; detail: string | null; duration: number | null; started_at: string | null; expires_at: string | null; call_id: string; lead_id: string | null; lead: string | null };
const TEXT: Record<string, [string, string]> = { available: ["Available", "ok"], pending: ["Not here yet", ""], consent_missing: ["Not kept: no agreement", "brass"],
  not_supplied: ["Not received", ""], failed: ["Could not be stored", "bad"], deleted: ["Deleted", ""] };

function Recordings() {
  const me = useMe();
  const [page, setPage] = useState(1);
  const r = useLoad<{ enabled: boolean; retention_days: number; total: number; items: Row[] }>(`/api/recordings?page=${page}`);
  if (r.error) return <ErrorBox error={r.error} retry={r.reload} />;
  if (!r.data) return <Loading />;
  return (
    <div className="stack">
      <p className="notice small">{r.data.enabled
        ? `Recording is on. Only callers who agree are recorded, and each recording is deleted after ${r.data.retention_days} days.`
        : "Recording is off, so nothing is being recorded."}{can(me, "settings.manage") && <> <Link href="/app/workspace/">Company settings</Link></>}</p>
      {r.data.items.length === 0 ? <Empty>No recordings.</Empty> : (
        <><div className="table-wrap"><table><thead><tr><th>Call</th><th>Customer</th><th>Length</th><th>Recording</th><th>Deleted on</th></tr></thead>
          <tbody>{r.data.items.map((x) => (
            <tr key={x.id}><td><Link href={`/app/call/?id=${x.call_id}`}>{x.started_at ? when(x.started_at) : "Open the call"}</Link></td>
              <td>{x.lead_id ? <Link href={`/app/lead/?id=${x.lead_id}`}>{x.lead || "Unknown caller"}</Link> : "Unknown caller"}</td>
              <td className="num">{duration(x.duration)}</td>
              <td><Badge tone={TEXT[x.status]?.[1]}>{TEXT[x.status]?.[0] || label(x.status)}</Badge>{x.status === "failed" && <div className="tiny muted">{x.detail}</div>}</td>
              <td className="small">{day(x.expires_at)}</td></tr>))}</tbody></table></div>
          <Pager page={page} total={r.data.total} size={30} onPage={setPage} /></>
      )}
    </div>
  );
}

export default function RecordingsPage() {
  return <Shell title="Call recordings"><Recordings /></Shell>;
}

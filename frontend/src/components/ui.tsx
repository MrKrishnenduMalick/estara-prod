"use client";

import Link from "next/link";
import { useCallback, useEffect, useState, type ReactNode } from "react";
import { api } from "@/lib/api";
import type { Card } from "@/lib/types";
import { area, beds } from "@/lib/format";
import Elevation from "./Elevation";

export function useLoad<T>(path: string | null, deps: unknown[] = []) {
  const [data, setData] = useState<T | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);
  const [tick, setTick] = useState(0);
  const reload = useCallback(() => setTick((t) => t + 1), []);
  useEffect(() => {
    if (!path) return;
    let live = true;
    api<T>(path)
      .then((d) => { if (live) { setData(d); setError(null); } })
      .catch((e: Error) => { if (live) setError(e.message); })
      .finally(() => { if (live) setLoading(false); });
    return () => { live = false; };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [path, tick, ...deps]);
  return { data, error, loading, reload, setData };
}

export function Temp({ t }: { t: string | null | undefined }) {
  if (!t) return null;
  const k = t.toLowerCase();
  return <span className={`badge ${k}`}><span className="dot" />{k.toUpperCase()}</span>;
}

export function Badge({ children, tone }: { children: ReactNode; tone?: string }) {
  return <span className={`badge ${tone || ""}`}>{children}</span>;
}

// The six visit states. Only "Confirmed" means a member of staff agreed to the time.
export const VISIT_LABEL: Record<string, string> = {
  requested: "Awaiting confirmation", confirmed: "Confirmed", reschedule_requested: "New time, awaiting confirmation",
  completed: "Completed", no_show: "No-show", cancelled: "Cancelled",
};
const VISIT_TONE: Record<string, string> = {
  requested: "brass", confirmed: "ok", completed: "", cancelled: "bad", no_show: "bad", reschedule_requested: "brass",
};
export function VisitStatus({ s }: { s: string }) {
  return <Badge tone={VISIT_TONE[s]}>{VISIT_LABEL[s] || s.replace(/_/g, " ")}</Badge>;
}

export function Loading({ rows = 4 }: { rows?: number }) {
  return (
    <div className="stack-s" aria-busy="true" aria-label="Loading">
      {[...Array(rows)].map((_, i) => <div key={i} className="skeleton" style={{ width: `${90 - i * 12}%` }} />)}
    </div>
  );
}

export function ErrorBox({ error, retry }: { error: string; retry?: () => void }) {
  return (
    <div className="notice bad row" role="alert">
      <span style={{ flex: 1 }}>{error}</span>
      {retry && <button className="btn small" onClick={retry}>Try again</button>}
    </div>
  );
}

export function Empty({ children }: { children: ReactNode }) {
  return <div className="notice">{children}</div>;
}

export function Stat({ value, label, hint }: { value: ReactNode; label: string; hint?: string }) {
  return (
    <div className="card tight stat">
      <div className="value num">{value}</div>
      <div className="label">{label}</div>
      {hint && <div className="tiny muted">{hint}</div>}
    </div>
  );
}

export function PropertyCard({ p, href }: { p: Card; href: string }) {
  const facts = [beds(p.bedrooms), area(p.area, p.area_unit), p.status_label].filter(Boolean);
  return (
    <Link href={href} className="prop">
      <div className="art"><Elevation code={p.code} type={p.type} floors={p.floors} height={150} /></div>
      <div className="body">
        <div className="between">
          <span className="price num">{p.price_text}</span>
          {p.availability !== "available" && <Badge tone={p.availability === "sold_out" ? "bad" : "brass"}>{p.availability_label}</Badge>}
        </div>
        {p.currency !== "USD" && <span className="price-usd">{p.price_usd_text}</span>}
        <h3>{p.name}</h3>
        <span className="small muted">{[p.locality, p.city, p.country].filter(Boolean).join(", ")}</span>
        <span className="small">{facts.join(", ")}</span>
        {p.listing_type === "rent" && <span className="tiny muted">For rent</span>}
        {p.data_source === "demo" && <span className="demo-flag" style={{ marginTop: "auto" }}>Fictional demo listing</span>}
        {p.availability_confirmed === false && <span className="tiny" style={{ marginTop: "auto", color: "var(--danger)" }}>Price and availability need confirming</span>}
      </div>
    </Link>
  );
}

export function List({ items }: { items: string[] | null | undefined }) {
  if (!items || !items.length) return <p className="muted small">None listed.</p>;
  return <ul style={{ margin: 0, paddingLeft: 18 }}>{items.map((x, i) => <li key={i}>{x}</li>)}</ul>;
}

export function Pager({ page, total, size, onPage }: { page: number; total: number; size: number;
  onPage: (p: number) => void }) {
  const pages = Math.max(1, Math.ceil(total / size));
  if (pages <= 1) return null;
  return (
    <div className="row" style={{ justifyContent: "center", marginTop: 16 }}>
      <button className="btn small" disabled={page <= 1} onClick={() => onPage(page - 1)}>Previous</button>
      <span className="small muted num">Page {page} of {pages}</span>
      <button className="btn small" disabled={page >= pages} onClick={() => onPage(page + 1)}>Next</button>
    </div>
  );
}

export function Bars({ rows, tone }: { rows: [string, number][]; tone?: string }) {
  const max = Math.max(1, ...rows.map(([, v]) => v));
  return (
    <div className="stack-s">
      {rows.map(([k, v]) => (
        <div key={k}>
          <div className="between small"><span>{k}</span><span className="num">{v.toLocaleString()}</span></div>
          <div className="bar" role="img" aria-label={`${k}: ${v}`}><span style={{ width: `${(v / max) * 100}%`, background: tone }} /></div>
        </div>
      ))}
    </div>
  );
}

export function Check({ ok }: { ok: boolean | null | undefined }) {
  if (ok == null) return <Badge>not run</Badge>;
  return <Badge tone={ok ? "ok" : "bad"}>{ok ? "pass" : "fail"}</Badge>;
}

/** The eight connection states, in the same words everywhere. */
const STATE: Record<string, [string, string]> = {
  not_configured: ["Not configured", ""],
  configuration_required: ["Configuration required", "brass"],
  connected: ["Connected", "warm"],
  healthy: ["Healthy", "ok"],
  degraded: ["Degraded", "brass"],
  authentication_failed: ["Authentication failed", "bad"],
  quota_exhausted: ["Quota exhausted", "bad"],
  temporarily_unavailable: ["Temporarily unavailable", "bad"],
  rate_limited: ["Rate limited", "brass"],
  untested: ["Not tested yet", ""],
};
export function State({ s }: { s: string }) {
  const [text, tone] = STATE[s] || [s.replace(/_/g, " "), ""];
  return <Badge tone={tone}><span className="dot" />{text}</Badge>;
}

export function Msg({ m }: { m: { ok: boolean; text: string } | null }) {
  if (!m) return null;
  return <p className={`notice small ${m.ok ? "good" : "bad"}`} role={m.ok ? "status" : "alert"}>{m.text}</p>;
}

/** Runs one action at a time and keeps its message. */
export function useAction() {
  const [busy, setBusy] = useState<string | null>(null);
  const [msg, setMsg] = useState<{ ok: boolean; text: string } | null>(null);
  const run = useCallback(async <T,>(name: string, fn: () => Promise<T>, done?: string | ((r: T) => string)): Promise<T | null> => {
    setBusy(name); setMsg(null);
    try {
      const r = await fn();
      if (done) setMsg({ ok: true, text: typeof done === "string" ? done : done(r) });
      return r;
    } catch (e) {
      setMsg({ ok: false, text: (e as Error).message });
      return null;
    } finally { setBusy(null); }
  }, []);
  return { busy, msg, run, setMsg };
}

export function Dialog({ title, children, onClose }: { title: string; children: ReactNode; onClose: () => void }) {
  const ref = useCallback((d: HTMLDialogElement | null) => { if (d && !d.open) d.showModal(); }, []);
  return (
    <dialog ref={ref} className="dialog" aria-label={title} onClose={onClose}
      onClick={(e) => { if (e.target === e.currentTarget) onClose(); }}>
      <div className="stack">
        <div className="between"><h2>{title}</h2><button className="btn small ghost" onClick={onClose}>Close</button></div>
        {children}
      </div>
    </dialog>
  );
}

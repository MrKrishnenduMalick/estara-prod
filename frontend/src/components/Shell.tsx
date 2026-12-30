"use client";

import Link from "next/link";
import { usePathname, useRouter } from "next/navigation";
import { createContext, useContext, useEffect, useState, type ReactNode } from "react";
import { api, clearSession, getMe, getToken, type Me } from "@/lib/api";
import { Mark } from "./Site";

const MeContext = createContext<Me | null>(null);
export const useMe = () => useContext(MeContext);
export const can = (me: Me | null, p: string) => !!me?.permissions.includes(p);

type Item = [href: string, label: string, permission?: string];
const NAV: { group?: string; items: Item[] }[] = [
  { items: [["/app/", "Overview"], ["/app/leads/", "Leads", "leads.read"], ["/app/pipeline/", "Pipeline", "leads.read"],
    ["/app/deals/", "Deals", "leads.read"]] },
  { group: "Calls", items: [["/app/calls/", "Calls", "calls.read"], ["/app/recordings/", "Recordings", "calls.read"],
    ["/app/transcripts/", "Transcripts", "calls.read"]] },
  { group: "Next steps", items: [["/app/visits/", "Site visits", "visits.read"], ["/app/tasks/", "Tasks", "leads.read"],
    ["/app/followups/", "Follow-up messages", "leads.read"]] },
  { group: "Inventory", items: [["/app/projects/", "Projects", "properties.read"], ["/app/properties/", "Units", "properties.read"],
    ["/app/matching/", "Property matching", "properties.read"], ["/app/imports/", "Import", "imports.manage"]] },
  { group: "Company", items: [["/app/analytics/", "Analytics", "analytics.read"], ["/app/team/", "Team", "team.read"],
    ["/app/knowledge/", "Approved documents", "knowledge.read"], ["/app/workspace/", "Company settings", "agent.read"]] },
  { group: "Administration", items: [["/app/setup/", "Setup", "settings.manage"], ["/app/integrations/", "Integrations", "integrations.manage"],
    ["/app/keys/", "API keys", "keys.manage"], ["/app/security/", "Security"], ["/app/audit/", "Audit log", "audit.read"]] },
];
// Tools for whoever maintains the agent. Salespeople never need them.
const ADVANCED: Item[] = [["/app/agent/", "Agent instructions", "settings.manage"], ["/app/settings/", "Common answers", "settings.manage"],
  ["/app/scoring/", "Lead scoring", "settings.manage"], ["/app/rag/", "Document search test", "settings.manage"],
  ["/app/scenarios/", "Decision tests", "settings.manage"], ["/app/geo/", "Distances and places", "settings.manage"],
  ["/app/dataset/", "Data quality", "settings.manage"]];

const active = (path: string, href: string) =>
  href === "/app/" ? path === "/app" || path === "/app/" : `${path.replace(/\/$/, "")}/`.startsWith(href);

export default function Shell({ title, actions, children }: { title: string; actions?: ReactNode; children: ReactNode }) {
  const path = usePathname();
  const router = useRouter();
  const [me, setMe] = useState<Me | null>(null);
  const [open, setOpen] = useState(false);
  useEffect(() => {
    if (!getToken()) { router.replace("/login/"); return; }
    // Signed-in user lives in localStorage, which only exists in the browser.
    // eslint-disable-next-line react-hooks/set-state-in-effect
    setMe(getMe());
    api<Me>("/api/auth/me").then((m) => { if (m.setup_two_step) router.replace("/login/?setup=1"); else setMe(m); }).catch(() => {});
  }, [router]);
  useEffect(() => { document.title = `${title} — ESTARA`; }, [title]);
  if (!me) return <div className="container" style={{ paddingTop: 80 }}><p className="muted">Loading…</p></div>;
  const link = ([href, label]: Item) => {
    const on = active(path, href);
    return <Link key={href} href={href} onClick={() => setOpen(false)} className={`nav-link ${on ? "active" : ""}`} aria-current={on ? "page" : undefined}>{label}</Link>;
  };
  const allowed = (items: Item[]) => items.filter(([, , p]) => !p || can(me, p));
  const advanced = allowed(ADVANCED);
  return (
    <MeContext.Provider value={me}>
      <div className="shell">
        <nav className={`rail ${open ? "open" : ""}`} aria-label="Dashboard">
          <Link href="/app/" className="brand"><Mark /> ESTARA</Link>
          {NAV.map((g, i) => {
            const items = allowed(g.items);
            return items.length > 0 && (
              <div key={i}>
                {g.group && <div className="nav-group">{g.group === "Administration" && me.workspace?.is_demo ? "Developer + Demo" : g.group}</div>}
                {items.map(link)}
              </div>
            );
          })}
          {advanced.length > 0 && (
            <details className="nav-advanced" open={advanced.some(([h]) => active(path, h)) || undefined}>
              <summary>{me.workspace?.is_demo ? "Developer + Demo tools" : "Advanced"}</summary>
              {advanced.map(link)}
            </details>
          )}
          <div style={{ marginTop: "auto", paddingTop: 20 }} className="stack-s">
            <div className="small" style={{ padding: "0 10px" }}>
              <div style={{ fontWeight: 650 }}>{me.full_name}</div>
              <div className="muted tiny">{me.role_label}, {me.workspace?.company}</div>
            </div>
            {me.workspace?.is_demo && <Link href="/talk/" className="nav-link">Public demo page</Link>}
            <button className="nav-link btn ghost" style={{ justifyContent: "flex-start", width: "100%" }}
              onClick={() => { clearSession(); router.replace("/login/"); }}>Sign out</button>
          </div>
        </nav>
        <div className="main">
          {me.workspace?.is_demo && <p className="notice tiny" style={{ marginBottom: 16 }}>Demo workspace: every person, call and property here is fictional.</p>}
          <header className="topbar">
            <div className="row" style={{ flexWrap: "nowrap" }}>
              <button className="btn menu-btn" aria-label="Open menu" aria-expanded={open} onClick={() => setOpen(!open)}>Menu</button>
              <h1>{title}</h1>
            </div>
            {actions && <div className="row">{actions}</div>}
          </header>
          {children}
        </div>
        {open && <div onClick={() => setOpen(false)} style={{ position: "fixed", inset: 0, zIndex: 20 }} aria-hidden="true" />}
      </div>
    </MeContext.Provider>
  );
}

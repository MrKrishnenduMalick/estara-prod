"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import Shell, { can, useMe } from "@/components/Shell";
import { Section } from "@/components/Intel";
import { Badge, Msg, useAction, useLoad } from "@/components/ui";
import { api, clearSession } from "@/lib/api";
import type { Member } from "@/lib/dash";

function Security() {
  const me = useMe();
  const router = useRouter();
  const a = useAction();
  const auth = useLoad<{ mode: string }>("/api/auth/config");
  const team = useLoad<Member[]>(can(me, "team.manage") ? "/api/team" : null);
  const without = (team.data || []).filter((m) => m.active && !m.two_step && ["admin", "manager"].includes(m.role));
  if (!me) return null;
  const local = auth.data?.mode === "local";
  return (
    <div className="stack" style={{ maxWidth: 860 }}>
      <Section title="Your account">
        <dl className="kv"><dt>Email</dt><dd>{me.email}</dd><dt>Role</dt><dd>{me.role_label}</dd>
          <dt>Two-step sign-in</dt><dd>{local ? <Badge tone={me.two_step ? "ok" : "brass"}>{me.two_step ? "On" : "Off"}</Badge> : "Managed by your company's sign-in service"}</dd></dl>
        <div className="row">
          {local && !me.two_step && !me.is_demo && <button className="btn primary" onClick={() => router.push("/login/?setup=1")}>Turn on two-step sign-in</button>}
          <button className="btn" disabled={!!a.busy} onClick={() => { if (window.confirm("Sign out on every device, including this one?")) a.run("out", () => api("/api/auth/sign-out-everywhere", { method: "POST" })).then(() => { clearSession(); router.replace("/login/"); }); }}>Sign out everywhere</button></div>
        {me.is_demo && <p className="tiny muted">Shared demo accounts cannot use two-step sign-in.</p>}
        <Msg m={a.msg} />
      </Section>
      {can(me, "team.manage") && local && <Section title="Team">
        {without.length ? <p className="small">Managers and administrators without two-step sign-in: {without.map((m) => m.name).join(", ")}. They are asked to set it up when they next sign in, except shared demo accounts.</p> : <p className="small">Every manager and administrator uses two-step sign-in.</p>}
        <p className="small"><Link href="/app/team/">Manage the team</Link>, including turning off an account or resetting two-step sign-in.</p></Section>}
      <Section title="How your data is protected">
        <ul className="small" style={{ margin: 0, paddingLeft: 18 }}>
          <li>The database itself keeps each company&apos;s records apart, not only the application.</li>
          <li>API keys and passwords for connections are encrypted and cannot be read back, by anyone.</li>
          <li>Recordings are private. They play only here, after sign-in, and each play is written to the audit log.</li>
          <li>The audit log cannot be edited or deleted from the dashboard.</li></ul>
        {can(me, "audit.read") && <Link className="small" href="/app/audit/">Open the audit log</Link>}
      </Section>
    </div>
  );
}

export default function SecurityPage() {
  return <Shell title="Security"><Security /></Shell>;
}

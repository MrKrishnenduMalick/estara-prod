"use client";

import Link from "next/link";
import { Suspense, useCallback, useEffect, useState, type FormEvent } from "react";
import { useRouter, useSearchParams } from "next/navigation";
import { Mark } from "@/components/Site";
import { api, getToken, saveSession, type Me } from "@/lib/api";
import { Supabase } from "@/lib/supabase";

type Cfg = { demo_mode: boolean; demo_accounts: { role: string; email: string }[]; demo_password: string | null };
type AuthCfg = { mode: "local" | "supabase"; supabase_url: string | null; supabase_anon_key: string | null };
type Choice = { slug: string; name: string };
type Reply = {
  token?: string; user?: Me; setup_two_step?: boolean; choose_workspace?: Choice[];
  two_step_required?: boolean; challenge?: string; supabase_two_step_required?: boolean;
};
type Step =
  | { at: "password" }
  | { at: "code"; challenge?: string; token?: string; factor?: string }
  | { at: "choose"; list: Choice[]; token?: string }
  | { at: "enrol"; secret: string; uri: string; token?: string; factor?: string }
  | { at: "new_password"; token: string };

function Login() {
  const router = useRouter();
  const sp = useSearchParams();
  const [auth, setAuth] = useState<AuthCfg | null>(null);
  const [cfg, setCfg] = useState<Cfg | null>(null);
  const [step, setStep] = useState<Step>({ at: "password" });
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [code, setCode] = useState("");
  const [note, setNote] = useState<{ bad: boolean; text: string } | null>(
    sp.get("expired") ? { bad: true, text: "Your session ended. Please sign in again." } : null);
  const [busy, setBusy] = useState(false);
  const supa = auth?.mode === "supabase" && auth.supabase_url && auth.supabase_anon_key
    ? new Supabase(auth.supabase_url, auth.supabase_anon_key) : null;

  const finish = useCallback((r: Reply) => {
    if (r.token && r.user) { saveSession(r.token, r.user); router.replace("/app/"); }
  }, [router]);

  const beginEnrol = useCallback(async () => {
    const s = await api<{ secret: string; uri: string }>("/api/auth/mfa/setup", { method: "POST" });
    setCode(""); setStep({ at: "enrol", ...s });
  }, []);

  useEffect(() => {
    api<AuthCfg>("/api/auth/config").then((a) => {
      setAuth(a);
      // Supabase invitation and password links return here with a short-lived token.
      const h = new URLSearchParams(window.location.hash.slice(1));
      const token = h.get("access_token");
      if (a.mode === "supabase" && token && ["invite", "recovery"].includes(h.get("type") || "")) {
        window.history.replaceState(null, "", window.location.pathname);
        setStep({ at: "new_password", token });
      } else if (a.mode === "local" && sp.get("setup") && getToken()) {
        beginEnrol().catch((e: Error) => setNote({ bad: true, text: e.message }));
      }
    }).catch((e: Error) => setNote({ bad: true, text: e.message }));
    api<Cfg>("/api/public/config").then(setCfg).catch(() => {});
  }, [sp, beginEnrol]);

  async function go(e: FormEvent | null, fn: () => Promise<void>) {
    e?.preventDefault();
    setBusy(true); setNote(null);
    try { await fn(); } catch (err) { setNote({ bad: true, text: (err as Error).message }); }
    setBusy(false);
  }

  async function answered(r: Reply, token?: string) {
    if (r.choose_workspace) return setStep({ at: "choose", list: r.choose_workspace, token });
    if (r.two_step_required) { setCode(""); return setStep({ at: "code", challenge: r.challenge }); }
    if (r.setup_two_step && r.token && r.user) { saveSession(r.token, r.user); return beginEnrol(); }
    if (r.supabase_two_step_required && supa && token) {
      const f = await supa.enrol(token);
      setCode("");
      return setStep({ at: "enrol", secret: f.secret, uri: f.uri, factor: f.factor, token });
    }
    finish(r);
  }
  const exchange = (token: string, workspace?: string) =>
    api<Reply>("/api/auth/exchange", { method: "POST", json: { access_token: token, workspace } }).then((r) => answered(r, token));

  const signIn = (e: FormEvent | null, workspace?: string) => go(e, async () => {
    if (!supa) return answered(await api<Reply>("/api/auth/login", { method: "POST", json: { email, password, workspace } }));
    const s = await supa.password(email, password);
    if (s.factor) { setCode(""); setStep({ at: "code", token: s.token, factor: s.factor }); } else await exchange(s.token);
  });

  const sendCode = (e: FormEvent) => go(e, async () => {
    const c = code.replace(/\s/g, "");
    if (step.at === "enrol" && step.token && step.factor && supa) return exchange(await supa.code(step.token, step.factor, c));
    if (step.at === "enrol") return finish(await api<Reply>("/api/auth/mfa/enable", { method: "POST", json: { code: c } }));
    if (step.at === "code" && step.token && step.factor && supa) return exchange(await supa.code(step.token, step.factor, c));
    if (step.at === "code") return finish(await api<Reply>("/api/auth/login/code", { method: "POST", json: { challenge: step.challenge, code: c } }));
  });

  const codeField = (
    <div className="field">
      <label htmlFor="code">Six-digit code</label>
      <input id="code" inputMode="numeric" autoComplete="one-time-code" pattern="[0-9 ]{6,8}" required autoFocus
        value={code} onChange={(e) => setCode(e.target.value)} />
    </div>
  );
  return (
    <main className="container" style={{ maxWidth: 460, paddingTop: 64 }}>
      <Link href="/" className="brand" style={{ padding: "0 0 24px" }}><Mark /> ESTARA</Link>
      {step.at === "password" && (
        <form className="card stack" onSubmit={(e) => signIn(e)}>
          <h1 style={{ fontSize: 24 }}>Sign in to the dashboard</h1>
          <div className="field">
            <label htmlFor="email">Email</label>
            <input id="email" type="email" autoComplete="username" required value={email} onChange={(e) => setEmail(e.target.value)} />
          </div>
          <div className="field">
            <label htmlFor="password">Password</label>
            <input id="password" type="password" autoComplete="current-password" required value={password} onChange={(e) => setPassword(e.target.value)} />
          </div>
          <div className="between">
            <button className="btn primary" disabled={busy || !auth}>{busy ? "Signing in…" : "Sign in"}</button>
            {supa && <button type="button" className="link small" disabled={!email || busy}
              onClick={() => go(null, async () => { await supa.recover(email); setNote({ bad: false, text: "If this address has an account, a link to set a new password is on its way." }); })}>
              Forgot your password?</button>}
          </div>
        </form>
      )}
      {step.at === "code" && (
        <form className="card stack" onSubmit={sendCode}>
          <h1 style={{ fontSize: 24 }}>Enter your code</h1>
          <p className="small muted">Open your authenticator app and enter the code it shows for ESTARA.</p>
          {codeField}
          <div className="row"><button className="btn primary" disabled={busy}>{busy ? "Checking…" : "Continue"}</button>
            <button type="button" className="btn ghost" onClick={() => setStep({ at: "password" })}>Start again</button></div>
        </form>
      )}
      {step.at === "enrol" && (
        <form className="card stack" onSubmit={sendCode}>
          <h1 style={{ fontSize: 24 }}>Protect your account</h1>
          <p className="small">Your role needs two-step sign-in. In an authenticator app (Google Authenticator, 1Password, Authy
            and others) add an account by entering this key, then type the code it shows.</p>
          <div className="field"><label htmlFor="secret">Setup key</label>
            <input id="secret" readOnly value={step.secret.replace(/(.{4})/g, "$1 ").trim()} onFocus={(e) => e.target.select()} style={{ fontFamily: "ui-monospace, monospace" }} /></div>
          <p className="small"><a href={step.uri}>Open in an authenticator app on this device</a></p>
          {codeField}
          <button className="btn primary" disabled={busy}>{busy ? "Checking…" : "Turn on and continue"}</button>
        </form>
      )}
      {step.at === "choose" && (
        <section className="card stack">
          <h1 style={{ fontSize: 24 }}>Which company?</h1>
          {step.list.map((w) => <button key={w.slug} className="btn" disabled={busy}
            onClick={() => (step.token ? go(null, () => exchange(step.token!, w.slug)) : signIn(null, w.slug))}>{w.name}</button>)}
        </section>
      )}
      {step.at === "new_password" && supa && (
        <form className="card stack" onSubmit={(e) => go(e, async () => {
          await supa.setPassword(step.token, password);
          setPassword(""); setStep({ at: "password" }); setNote({ bad: false, text: "Password saved. Sign in with it now." });
        })}>
          <h1 style={{ fontSize: 24 }}>Choose a password</h1>
          <div className="field"><label htmlFor="np">New password (12 characters or more)</label>
            <input id="np" type="password" autoComplete="new-password" minLength={12} required value={password} onChange={(e) => setPassword(e.target.value)} /></div>
          <button className="btn primary" disabled={busy}>Save password</button>
        </form>
      )}
      {note && <p className={`notice small ${note.bad ? "bad" : "good"}`} style={{ marginTop: 16 }} role={note.bad ? "alert" : "status"}>{note.text}</p>}
      {step.at === "password" && cfg?.demo_mode && cfg.demo_accounts.length > 0 && (
        <section className="card stack-s" style={{ marginTop: 16 }}>
          <h3>Demo sign-ins</h3>
          <p className="small muted">Fictional staff accounts. Password: <code>{cfg.demo_password}</code></p>
          <div className="row">
            {cfg.demo_accounts.map((a) => (
              <button key={a.email} type="button" className="btn small"
                onClick={() => { setEmail(a.email); setPassword(cfg.demo_password || ""); }}>
                Use {a.role.toLowerCase()}
              </button>
            ))}
          </div>
        </section>
      )}
    </main>
  );
}

export default function LoginPage() {
  return <Suspense><Login /></Suspense>;
}

// Supabase Auth over its public REST API: password sign-in, then an authenticator code. Only the
// publishable key is used here. ESTARA's API checks the result and issues its own session.

type Factor = { id: string; factor_type: string; status: string };
type Session = { access_token: string; user?: { factors?: Factor[] } };

export class Supabase {
  constructor(private url: string, private key: string) {}

  private async call<T>(path: string, body?: unknown, token?: string): Promise<T> {
    let res: Response;
    try {
      res = await fetch(`${this.url}/auth/v1${path}`, {
        method: body === undefined ? "GET" : "POST",
        headers: { apikey: this.key, "Content-Type": "application/json", ...(token ? { Authorization: `Bearer ${token}` } : {}) },
        body: body === undefined ? undefined : JSON.stringify(body),
      });
    } catch { throw new Error("Could not reach the sign-in service. Check your connection."); }
    const data = await res.json().catch(() => ({}));
    if (!res.ok) {
      if (res.status === 429) throw new Error("Too many attempts. Wait a few minutes and try again.");
      const msg = String(data.msg || data.error_description || data.message || "");
      if (/invalid login/i.test(msg)) throw new Error("Wrong email or password");
      if (/invalid.*(totp|code)/i.test(msg)) throw new Error("That code is not right. Try the newest one");
      throw new Error(msg || `Sign-in failed (${res.status})`);
    }
    return data as T;
  }

  async password(email: string, password: string): Promise<{ token: string; factor: string | null }> {
    const s = await this.call<Session>("/token?grant_type=password", { email, password });
    const f = s.user?.factors?.find((x) => x.factor_type === "totp" && x.status === "verified");
    return { token: s.access_token, factor: f?.id ?? null };
  }

  /** Start two-step sign-in for an account that has none. */
  async enrol(token: string): Promise<{ factor: string; secret: string; uri: string }> {
    const r = await this.call<{ id: string; totp: { secret: string; uri: string } }>("/factors",
      { factor_type: "totp", friendly_name: `ESTARA ${Date.now()}` }, token);
    return { factor: r.id, secret: r.totp.secret, uri: r.totp.uri };
  }

  async code(token: string, factor: string, code: string): Promise<string> {
    const c = await this.call<{ id: string }>(`/factors/${factor}/challenge`, {}, token);
    const s = await this.call<Session>(`/factors/${factor}/verify`, { challenge_id: c.id, code }, token);
    return s.access_token;
  }

  async recover(email: string): Promise<void> {
    await this.call(`/recover?redirect_to=${encodeURIComponent(`${window.location.origin}/login/`)}`, { email });
  }

  async setPassword(token: string, password: string): Promise<void> {
    const res = await fetch(`${this.url}/auth/v1/user`, {
      method: "PUT",
      headers: { apikey: this.key, "Content-Type": "application/json", Authorization: `Bearer ${token}` },
      body: JSON.stringify({ password }),
    });
    if (!res.ok) throw new Error((await res.json().catch(() => ({}))).msg || "The password could not be saved");
  }
}

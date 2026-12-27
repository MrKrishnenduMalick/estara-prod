"use client";

import Link from "next/link";
import Shell from "@/components/Shell";
import { Badge, ErrorBox, Loading, useLoad } from "@/components/ui";

type Agent = {
  name: string; company: string; prompt_version: string; first_message: string; system_prompt: string; limits: Record<string, number>;
  tools: { name: string; description: string; writes: boolean; parameters: { name: string; type: string; description: string; required: boolean }[] }[];
};

export default function AgentPage() {
  const a = useLoad<Agent>("/api/agent");
  return (
    <Shell title="Agent instructions">
      {a.error ? <ErrorBox error={a.error} retry={a.reload} /> : !a.data ? <Loading rows={8} /> : (
        <div className="stack">
          <section className="card stack-s">
            <h2>{a.data.name}, for {a.data.company}</h2>
            <p className="quote">{a.data.first_message}</p>
            <p className="small muted">Instructions version {a.data.prompt_version}. Calls last up to {a.data.limits.max_call_seconds / 60} minutes; a person is offered after {a.data.limits.offer_handover_after_seconds / 60}. A lookup that takes longer than {a.data.limits.tool_timeout_seconds} seconds is given up, and the agent says the team will confirm.</p>
            <p className="small">Change the greeting, name and notes in <Link href="/app/workspace/">Company settings</Link>, then set up the agent again in <Link href="/app/integrations/">Integrations</Link>.</p>
          </section>
          <section className="card stack-s">
            <h2>The eight lookups</h2>
            <p className="small muted">The agent has no facts of its own. Prices, availability, dates and documents come only from these.</p>
            {a.data.tools.map((t) => (
              <details key={t.name}><summary><code>{t.name}</code> {t.writes && <Badge>Saves</Badge>}</summary>
                <div className="stack-s" style={{ padding: "8px 0 12px" }}><p className="small">{t.description}</p>
                  <div className="table-wrap"><table><tbody>{t.parameters.map((p) => <tr key={p.name}><td><code>{p.name}</code>{p.required && <span className="tiny muted"> required</span>}</td><td className="tiny muted">{p.type}</td><td className="wrap small">{p.description}</td></tr>)}</tbody></table></div></div></details>))}
          </section>
          <section className="card stack-s"><h2>Full instructions</h2><pre>{a.data.system_prompt}</pre></section>
        </div>
      )}
    </Shell>
  );
}

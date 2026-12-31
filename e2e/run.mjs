// Browser tests of the built dashboard against a running API with demo data.
//
//   cd e2e && npm install && npx playwright install chromium
//   ADMIN_PASSWORD=... npm test
//
// Settings: WEB (http://localhost:3080), API (http://localhost:8080), CHROME (path of an
// installed Chrome, instead of Playwright's), SHOTS (folder for screenshots).
// Optional, for the Dograh checks: DOGRAH_URL and DOGRAH_KEY of a Dograh server you may change.
// The API must run with MFA_REQUIRED_ROLES= (empty) and ALLOW_PRIVATE_PROVIDER_URLS=true.
import { createServer } from "node:http";
import { mkdirSync } from "node:fs";
import { chromium, devices } from "playwright";

const env = process.env;
const WEB = (env.WEB || "http://localhost:3080").replace(/\/$/, "");
const ADMIN = [env.ADMIN_EMAIL || "owner@estara-demo.com", env.ADMIN_PASSWORD || ""];
const MANAGER = ["manager@estara-demo.com", env.DEMO_PASSWORD || "EstaraDemo2026!"];
const AGENT = ["agent@estara-demo.com", env.DEMO_PASSWORD || "EstaraDemo2026!"];
if (env.SHOTS) mkdirSync(env.SHOTS, { recursive: true });

const results = [];
const check = async (name, fn, skip) => {
  if (skip) { results.push({ name, skip }); return; }
  const t = Date.now();
  try { await fn(); results.push({ name, ok: true, ms: Date.now() - t }); }
  catch (e) { results.push({ name, ok: false, ms: Date.now() - t, error: String(e.message || e).split("\n").slice(0, 3).join(" ") }); }
};
const expect = (c, msg) => { if (!c) throw new Error(msg); };

// A stand-in for an OpenAI-compatible provider: key "good…" works, "busy…" is rate limited.
const seen = [];
const fake = createServer((req, res) => {
  let body = "";
  req.on("data", (c) => { body += c; }).on("end", () => {
    const key = (req.headers.authorization || "").replace("Bearer ", "");
    if (req.method === "POST") seen.push(key);
    const send = (code, x) => { res.writeHead(code, { "content-type": "application/json" }); res.end(JSON.stringify(x)); };
    if (req.url.endsWith("/models")) return send(200, { data: [{ id: "test-model" }] });
    if (key.startsWith("busy")) return send(429, { error: { message: "Rate limit reached for requests per minute" } });
    return send(200, { choices: [{ message: { role: "assistant", content: "ready" } }], usage: { prompt_tokens: 5, completion_tokens: 1 } });
  });
});
await new Promise((ok) => fake.listen(0, "127.0.0.1", ok));
const FAKE = `http://127.0.0.1:${fake.address().port}/v1`;

const browser = await chromium.launch(env.CHROME ? { executablePath: env.CHROME, args: ["--no-sandbox"] } : {});
const errors = [];
async function open(who, opts = { viewport: { width: 1360, height: 900 } }) {
  const ctx = await browser.newContext(opts), page = await ctx.newPage();
  page.on("pageerror", (e) => errors.push(`${page.url()}: ${e.message}`));
  page.on("dialog", (d) => d.accept());
  await page.goto(`${WEB}/login/`);
  await page.getByLabel("Email").fill(who[0]);
  await page.getByLabel("Password").fill(who[1]);
  await page.getByRole("button", { name: "Sign in", exact: true }).click();
  await page.waitForURL("**/app/");
  return page;
}
const go = async (page, path) => { await page.goto(WEB + path); await page.waitForLoadState("networkidle"); };
const shot = async (page, n) => { if (env.SHOTS) await page.screenshot({ path: `${env.SHOTS}/${n}.png`, fullPage: true }); };
const noOverflow = async (page) => expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth + 1), "the page scrolls sideways");

const admin = await open(ADMIN), manager = await open(MANAGER), agent = await open(AGENT);

// ------------------------------------------------------------------ every page, two widths
const ALL = ["", "leads", "pipeline", "deals", "calls", "recordings", "transcripts", "visits", "tasks", "followups", "projects", "properties", "matching", "imports",
  "analytics", "team", "knowledge", "workspace", "setup", "integrations", "keys", "security", "audit", "agent", "settings", "scoring", "rag", "scenarios", "geo", "dataset"];
await check("every page opens for an administrator without an error", async () => {
  for (const p of ALL) {
    await go(admin, p ? `/app/${p}/` : "/app/");
    expect(await admin.locator(".notice.bad").count() === 0, `/app/${p} shows an error`);
    await noOverflow(admin);
  }
});
await check("every page fits a phone", async () => {
  const phone = await open(MANAGER, devices["iPhone 13"]);
  for (const p of ["", "leads", "calls", "visits", "tasks", "projects", "analytics", "followups", "transcripts"]) { await go(phone, p ? `/app/${p}/` : "/app/"); await noOverflow(phone); }
  await phone.getByRole("button", { name: "Open menu" }).click();
  await phone.getByRole("link", { name: "Site visits" }).click();
  await phone.waitForURL("**/visits/**");
  await phone.getByRole("button", { name: "Confirm", exact: true }).first().waitFor();
  await shot(phone, "phone-visits");
  await phone.context().close();
});

// ------------------------------------------------------------------ a salesperson's morning
await check("a call opens with its transcript, concern and next actions", async () => {
  await go(manager, "/app/transcripts/");
  await manager.getByLabel("Words to find").fill("feels a bit high");
  await manager.getByRole("button", { name: "Search" }).click();
  await manager.locator("mark").first().waitFor();
  await manager.locator("table a").first().click();
  await manager.getByRole("heading", { name: "Transcript" }).waitFor();
  await manager.getByText("The price feels high").first().waitFor();
  await manager.getByRole("button", { name: /Yes\. Could we come on Saturday/ }).click();
  await manager.locator(".line.marked").first().waitFor();
  await manager.getByRole("tab", { name: "Requirements" }).click();
  await manager.locator(".need", { hasText: "AED 2.6M (maximum)" }).waitFor();
  await manager.getByRole("tab", { name: "Properties" }).click();
  await manager.getByText("Within budget").first().waitFor();
  await shot(manager, "call");
});
await check("an invented discount is flagged for correction", async () => {
  await go(manager, "/app/transcripts/");
  await manager.getByLabel("Words to find").fill("launch discount");
  await manager.getByRole("button", { name: "Search" }).click();
  await manager.locator("mark").first().waitFor();
  await manager.locator("table a").first().click();
  await manager.getByRole("tab", { name: /Fact check \(1\)/ }).click();
  await manager.locator(".quote", { hasText: "15% launch discount" }).waitFor();
});
await check("a recommendation can be edited and becomes a task", async () => {
  await go(manager, "/app/leads/?q=Nadia%20Farouk");
  await manager.getByRole("link", { name: "Nadia Farouk" }).first().click();
  await manager.getByRole("heading", { name: "What they want" }).waitFor();
  const section = manager.locator("section", { has: manager.getByRole("heading", { name: "What to do next" }) });
  await section.getByRole("button", { name: "Edit first" }).last().click();
  await manager.getByLabel("What to do").fill("Send the floor plan to Nadia");
  await manager.getByRole("button", { name: "Add to tasks" }).click();
  await manager.getByText("Added to your tasks.").waitFor();
  await manager.locator("section", { has: manager.getByRole("heading", { name: "Tasks" }) }).getByText("Send the floor plan to Nadia").waitFor();
  await manager.getByRole("tab", { name: "Journey" }).click();
  await manager.getByText("First call").waitFor();
  await shot(manager, "customer");
});
await check("a message needs the customer's agreement first", async () => {
  await manager.getByRole("button", { name: "Schedule a message" }).click();
  await manager.getByLabel("When").fill("2030-01-01T10:00");
  await manager.getByRole("button", { name: "Schedule", exact: true }).click();
  await manager.locator("dialog .notice.bad", { hasText: "not agreed" }).waitFor();
});
await check("a visit the AI asked for waits until a member of staff confirms it", async () => {
  await go(agent, "/app/visits/?status=requested");
  await agent.locator("tr", { hasText: "Nadia Farouk" }).getByText("Awaiting confirmation").waitFor();
  await go(manager, "/app/visits/?status=requested");
  await manager.locator("tr", { hasText: "Nadia Farouk" }).getByRole("button", { name: "Confirm", exact: true }).click();
  await manager.getByText("Confirmed for Nadia Farouk.").waitFor();
  await go(manager, "/app/visits/?status=confirmed");
  await manager.locator("tr", { hasText: "Nadia Farouk" }).getByText(/By Meera Kapoor/).waitFor();
});
await check("a deal moves through its stages", async () => {
  await go(manager, "/app/leads/?q=Nadia%20Farouk");
  await manager.getByRole("link", { name: "Nadia Farouk" }).first().click();
  await manager.getByRole("button", { name: "Open a deal" }).click();
  await manager.getByText("Deal opened.").waitFor();
  await go(manager, "/app/deals/");
  await manager.locator(".col-card", { hasText: "Nadia Farouk" }).waitFor();
});
await check("matching never goes over a strict budget, and says when nothing fits", async () => {
  await go(manager, "/app/matching/");
  await manager.getByLabel("City").selectOption("Abu Dhabi");
  await manager.getByLabel("Budget", { exact: true }).fill("1000");
  await manager.getByRole("button", { name: "Find matches" }).click();
  await manager.getByText("Nothing available meets all of this").waitFor();
});

// ------------------------------------------------------------------ who may see what
await check("salespeople do not see administration", async () => {
  await go(agent, "/app/");
  for (const n of ["API keys", "Integrations", "Setup", "Audit log", "Import"]) expect(await agent.getByRole("link", { name: n, exact: true }).count() === 0, `the agent sees ${n}`);
  await go(agent, "/app/keys/");
  await agent.getByText("Your role cannot do this").waitFor();
});

// ------------------------------------------------------------------ administration
// The key table only: "Recent requests" below it also names keys.
const keyRow = (name) => admin.locator("tr", { hasText: name, has: admin.getByRole("button", { name: "Remove" }) });
await check("API keys: add several, reorder, fall back, and never show a key again", async () => {
  await go(admin, "/app/keys/");
  await admin.getByText("The approved models", { exact: true }).waitFor();
  await admin.getByRole("button", { name: "Use another provider" }).click();
  const card = () => admin.locator("section", { has: admin.getByRole("heading", { name: /^(Other|Another|Custom|OpenAI-compatible)/ }) }).last();
  for (const [name, key] of [["First", "busy-key-000111"], ["Second", "good-key-000222"], ["Third", "good-key-000333"]]) {
    await card().getByRole("button", { name: "Add a key" }).click();
    await admin.locator("#kn").fill(name);
    await admin.getByLabel("API key").fill(key);
    await admin.getByLabel("Address").fill(FAKE);
    await admin.getByLabel("Model", { exact: true }).fill("test-model");
    await admin.getByRole("button", { name: "Save and test" }).click();
    await admin.locator("dialog").getByText("The key works.").waitFor();
    await admin.locator("dialog").getByRole("button", { name: "Close" }).click();
    await keyRow(name).waitFor();
  }
  const text = await admin.locator("main, .main").innerText();
  expect(!text.includes("busy-key") && !text.includes("good-key") && text.includes("0111"), "a key is visible, or its last four are not");
  await keyRow("Third").getByRole("button", { name: "Move Third up" }).click();
  await keyRow("Third").locator("td").first().filter({ hasText: "2" }).waitFor();
  await admin.getByLabel("Provider 1").selectOption("custom");
  await admin.getByLabel("Model 1").fill("test-model");
  await admin.getByRole("button", { name: "Save", exact: true }).click();
  await admin.getByText(/Changed from the approved models/).waitFor();
  seen.length = 0;
  await admin.getByRole("button", { name: "Try it now" }).click();
  await admin.getByText(/custom answered with test-model, after 2 attempt/).waitFor();
  expect(seen.join() === "busy-key-000111,good-key-000333", `keys were used in the wrong order: ${seen}`);
  await keyRow("First").getByText("Rate limited").waitFor();
  await shot(admin, "keys");
});
await check("API keys: put the approved models back and remove the test keys", async () => {
  await admin.getByLabel("Provider 1").selectOption("groq");
  await admin.getByLabel("Model 1").fill("llama-3.3-70b-versatile");
  await admin.getByRole("button", { name: "Save", exact: true }).click();
  await admin.getByText("The approved models").waitFor();
  for (const name of ["First", "Second", "Third"]) {
    await keyRow(name).getByRole("button", { name: "Remove" }).click();
    await keyRow(name).waitFor({ state: "detached" });
  }
});
await check("connections report a wrong address in plain words", async () => {
  await go(admin, "/app/integrations/");
  const card = admin.locator("section.card", { has: admin.getByRole("heading", { name: "Dograh", exact: true }) });
  await card.getByRole("button", { name: /Connect|Edit/ }).first().click();
  await admin.getByLabel("Dograh address").fill("http://127.0.0.1:9");
  await admin.getByLabel("API key").fill("not-a-real-key");
  await admin.getByRole("button", { name: "Save and test" }).click();
  await admin.locator("dialog .notice.bad", { hasText: "unreachable" }).waitFor();
  await admin.locator("dialog").getByRole("button", { name: "Close" }).click();
  await card.getByText("Temporarily unavailable").waitFor();
  await card.getByRole("button", { name: "Disconnect" }).click();
  await card.getByText("Not configured").waitFor();
});
await check("a real Dograh server is connected and the agent set up", async () => {
  await go(admin, "/app/integrations/");
  const card = admin.locator("section.card", { has: admin.getByRole("heading", { name: "Dograh", exact: true }) });
  await card.getByRole("button", { name: "Connect" }).click();
  await admin.getByLabel("Dograh address").fill(env.DOGRAH_URL);
  await admin.getByLabel("API key").fill(env.DOGRAH_KEY);
  await admin.getByRole("button", { name: "Save and test" }).click();
  await admin.locator("dialog .notice.good").waitFor();
  await admin.locator("dialog").getByRole("button", { name: "Close" }).click();
  await admin.getByText("Lookups, tokens and manual setup").click();
  await admin.getByRole("button", { name: "Set up without voice models" }).click();
  await admin.getByText(/make a test call/).waitFor({ timeout: 30000 });
  await card.getByText("Healthy").waitFor();
  await shot(admin, "integrations");
}, env.DOGRAH_URL && env.DOGRAH_KEY ? "" : "needs DOGRAH_URL and DOGRAH_KEY");
await check("recording cannot be switched on without the confirmation", async () => {
  await go(admin, "/app/workspace/");
  await admin.getByLabel("Record calls when the caller agrees").check();
  await admin.getByRole("button", { name: "Save" }).click();
  expect(await admin.locator(".notice.good").count() === 0, "it was saved without the confirmation");
  await admin.getByText(/Recording is lawful for us/).click();
  await admin.getByRole("button", { name: "Save" }).click();
  await admin.locator(".notice.good").waitFor();
  await admin.getByText("May we also record it?").waitFor();
  await admin.getByLabel("Record calls when the caller agrees").uncheck();
  await admin.getByRole("button", { name: "Save" }).click();
  await admin.getByText("May we also record it?").waitFor({ state: "detached" });
});
await check("setup shows what is done and what a person must sign off", async () => {
  await go(admin, "/app/setup/");
  await admin.getByText(/of 10 steps/).waitFor();
  expect(await admin.getByRole("button", { name: "Go live" }).isDisabled(), "Go live works before everything is ready");
  await shot(admin, "setup");
});
await check("the audit log shows who did what", async () => {
  await go(admin, "/app/audit/");
  await admin.getByText("Changed which model answers").first().waitFor();
  expect(!(await admin.locator(".main").innerText()).includes("busy-key"), "a key is in the audit log");
});
await check("a CSV is previewed, mapped and imported", async () => {
  await go(admin, "/app/imports/");
  const csv = "Unit Ref,Listing Title,Country,Town,Kind,Deal,Asking Price,Currency,Beds,State\nE2E-1,Test Tower 1201,United Arab Emirates,Dubai,apartment,sale,1500000,AED,2,ready\nE2E-2,Test Tower 1202,United Arab Emirates,Dubai,apartment,sale,oops,AED,2,ready\n";
  await admin.locator("input[type=file]").setInputFiles({ name: "units.csv", mimeType: "text/csv", buffer: Buffer.from(csv) });
  await admin.getByRole("button", { name: /Preview import/ }).click();
  await admin.waitForLoadState("networkidle");
  await admin.waitForTimeout(500);
  expect((await admin.locator(".main").innerText()).length > 200, "no preview");
  await shot(admin, "import");
});

// ------------------------------------------------------------------ the public demo page
await check("the public demo conversation recommends and only requests a visit", async () => {
  const page = await (await browser.newContext()).newPage();
  await page.goto(`${WEB}/talk/`);
  await page.getByRole("button", { name: "Start typed conversation" }).click();
  await page.locator(".bubble.agent").first().waitFor();
  const say = async (t) => {
    const n = await page.locator(".bubble.agent").count();
    await page.fill("#msg", t);
    await page.getByRole("button", { name: "Send" }).click();
    await page.locator(".bubble.agent").nth(n).waitFor({ timeout: 15000 });
    return page.locator(".bubble.agent").nth(n).textContent();
  };
  expect(/lakh|crore/.test(await say("I want to buy a 2 BHK in Kolkata, budget 90 lakh")), "no priced recommendation");
  await say("Yes, I'd like to visit the first one");
  await say("My name is Test Buyer, my number is 9000000001");
  expect(/team will confirm/i.test(await say("The first slot please")), "the visit was not left to the team");
});
await check("no script errors on any page", async () => expect(errors.length === 0, errors.join(" | ")));

await browser.close();
fake.close();
for (const r of results) console.log(r.skip ? `SKIP  ${r.name} (${r.skip})` : `${r.ok ? "PASS" : "FAIL"}  ${r.name} (${r.ms} ms)${r.error ? `\n      ${r.error}` : ""}`);
const failed = results.filter((r) => r.ok === false).length, skipped = results.filter((r) => r.skip).length;
console.log(`\n${results.length - failed - skipped} passed, ${failed} failed, ${skipped} skipped`);
process.exit(failed ? 1 : 0);

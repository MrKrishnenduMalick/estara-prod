# ESTARA

**Real Estate CRM with Integrated Inbound Voice Operations**, by BILEKSA.

A buyer calls your project number. An AI agent answers, says that it is an AI, finds out what the
buyer needs, offers only units you really have, notes their worries in their own words, and asks
for a site visit. Your team confirms the visit. The dashboard then shows the salesperson who the
buyer is, what they want, what is holding them back, and what to do next.

| Part | Technology | Job |
| --- | --- | --- |
| Voice | Dograh with Deepgram Nova-3, Groq (primary and fallback) and Rumik Silk Mulberry | Hears, speaks, takes turns |
| `backend/` | Python, FastAPI | Every fact, decision, record and permission |
| `frontend/` | Next.js, exported as static files | The dashboard and a public demo page |
| Database | PostgreSQL (Supabase) with pgvector and pg_trgm | Records, kept apart for each company by the database itself |
| `dataset/` | JSON, CSV | A fictional inventory for demonstrations |

## Try it on your computer

You need Docker and Python 3. Nothing is bought and no key is needed to look around.

```bash
python scripts/start.py
```

On first run, ESTARA creates private settings and prints the one-time owner password. The launcher
then builds and starts the database, API, worker and dashboard, and waits for the API health check.
On later runs, it reuses the existing settings. It does not reset your database or touch your
separately running Dograh installation.

Open <http://localhost:3080/login>. The first start takes a few minutes while the fictional demo
data loads. Without Docker, follow [docs/LOCAL_INSTALL.md](docs/LOCAL_INSTALL.md).

To make it answer calls, open **Setup** in the dashboard and follow the ten steps, or read
[docs/DOGRAH_SETUP.md](docs/DOGRAH_SETUP.md).

> **Decide this before your first call.** For live calls, add two enabled Groq keys: the first is primary and the second is the fallback. The
> voice stack uses Deepgram for listening and Rumik Mulberry for speaking. See
> [Dograh setup](docs/DOGRAH_SETUP.md).

## What it will not do

These hold in code and, where marked, in the database:

- The agent has no facts of its own. Prices, availability and dates come only from lookups.
- A unit that is sold, or whose price nobody confirmed recently, is never offered.
- The AI can ask for a visit but cannot confirm one. *(database)*
- One company can never read or change another's records. *(database)*
- Calls are not recorded unless you switch it on, and then only when the caller agrees.
- It never calls anyone. This version answers calls only.

After each call the transcript is checked against your records, and anything the agent said without
support is flagged for correction. This finds mistakes; it cannot prevent every one.

## Guides

| For | Read |
| --- | --- |
| Setting up a new client | [CLIENT_ONBOARDING_GUIDE.md](CLIENT_ONBOARDING_GUIDE.md) |
| Salespeople and managers | [SALES_INTELLIGENCE_DASHBOARD_GUIDE.md](SALES_INTELLIGENCE_DASHBOARD_GUIDE.md) |
| API keys, models and fallback | [LLM_PROVIDER_AND_KEY_MANAGEMENT.md](LLM_PROVIDER_AND_KEY_MANAGEMENT.md) |
| Installing | [Local](docs/LOCAL_INSTALL.md), [Supabase](docs/SUPABASE_SETUP.md), [moving to a server](docs/DEPLOYMENT.md), [settings](docs/ENVIRONMENT_VARIABLES.md) |
| Connecting | [Dograh](docs/DOGRAH_SETUP.md), [providers](docs/PROVIDER_CONFIGURATION.md), [telephone](docs/TELEPHONY_SETUP.md), [public address](docs/TUNNEL.md) |
| Running it safely | [Security](docs/SECURITY.md), [privacy and retention](docs/PRIVACY_AND_RETENTION.md), [migrations and backups](docs/DATABASE_MIGRATIONS.md) |
| When something is wrong | [Troubleshooting](docs/TROUBLESHOOTING.md) |
| Before real customers | [Live-call checklist](docs/LIVE_CALL_CHECKLIST.md), [KNOWN_LIMITATIONS.md](KNOWN_LIMITATIONS.md) |
| Developers | [Architecture](docs/ARCHITECTURE.md), [testing](docs/TESTING.md), [CHANGELOG.md](CHANGELOG.md) |
| Selling | [collateral/](collateral/): demo script, one-pager, and templates for the pilot agreement, DPA and privacy notice |
| This delivery | [Implementation report](FINAL_IMPLEMENTATION_REPORT.md), [compliance matrix](REQUIREMENT_COMPLIANCE_MATRIX.md), [test report](TEST_REPORT.md) |

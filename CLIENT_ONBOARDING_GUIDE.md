# Setting up a new client

No code changes and no rebuild. One operator does part A on the server; the client's administrator
does part B in the dashboard. The **Setup** page follows the same order and shows what is left.

## Before you start

Ask the client to open these accounts in their own name, and to invite you as a collaborator. Nobody
sends a password or key by email or chat.

| Account | For |
| --- | --- |
| Supabase | Database, staff sign-in, private storage |
| Telephone provider for their country | The project number. Order it first: papers can take days |
| Deepgram, Groq, Google AI Studio (Gemini), Rumik | Listening, thinking, speaking |
| Cloudflare and a domain | A fixed public address |
| Mail service, WhatsApp Business | Follow-up messages, if wanted |

Also ask for: a list of units with prices and the date they were last confirmed; approved brochures,
FAQs and policies; the sales team's names, emails and working hours; the number to transfer calls to.

## Choose how the client is kept separate

| | Own installation (the plan's model) | Shared installation |
| --- | --- | --- |
| Database, keys, storage, server | The client's | Yours |
| Kept apart by | Separate systems | Row security in one database |
| Use for | Production clients | Your own demo and trial workspaces |

## A. Operator, on the server

1. Prepare the server or computer and settings: [LOCAL_INSTALL.md](docs/LOCAL_INSTALL.md) or
   [DEPLOYMENT.md](docs/DEPLOYMENT.md), with [SUPABASE_SETUP.md](docs/SUPABASE_SETUP.md).
2. Create the company:

   ```bash
   cd backend
   python -m app.provision migrate
   python -m app.provision create-workspace --slug acme --company "Acme Developers" \
     --market AE --agent Tara --admin-email owner@acme.example --admin-name "Their Name"
   python -m app.provision check
   ```

   Markets: `AE`, `US`, `GB`, `AU`, `IN`. In a country with several time zones add, for example,
   `--timezone Australia/Perth`. With built-in sign-in, a one-time password is shown once; with
   Supabase, invite the same address there.
3. Give the API a public address: [TUNNEL.md](docs/TUNNEL.md).
4. Start Dograh: [DOGRAH_SETUP.md](docs/DOGRAH_SETUP.md).

`provision suspend --slug acme` stops a company at once; `resume` brings it back.

## B. Administrator, in the dashboard

| # | Page | Do |
| --- | --- | --- |
| 1 | Sign in | Set up two-step sign-in |
| 2 | Company settings | Check names, country and greeting. Leave recording off unless counsel agreed. Add notes about how you work, and the transfer number |
| 3 | Integrations | Public address: Test |
| 4 | API keys | Add at least one Groq and one Gemini key |
| 5 | Integrations | Connect Deepgram, Rumik, the telephone provider and Dograh. Each is tested when you save |
| 6 | Team | Add people, roles, languages and working hours |
| 7 | Import | Upload units (below) |
| 8 | Approved documents | Upload, read, and mark each one verified. The agent uses only verified ones |
| 9 | Advanced > Common answers | Set the **Site visit times**: days, times, length and how many at once. Add short approved answers to common questions |
| 10 | Integrations | **Set up the agent** |
| 11 | Setup | Make the test call, then work through [LIVE_CALL_CHECKLIST.md](docs/LIVE_CALL_CHECKLIST.md) |

**Importing units.** CSV, Excel or JSON. These columns are required; other names are recognised or can
be matched on screen:

`property_id, property_name, country, city, property_type, listing_type, price, currency, area,
construction_status`

Add `project_name`, `locality`, `bedrooms`, `availability_status`, `possession_date` and
`verification_date` if you have them: the agent can only offer what it can prove. The preview shows
errors, duplicates and changes before anything is saved, and every import stays listed with its errors. An import cannot be undone in one step: import a
corrected file, which updates the same units.

A unit not confirmed for longer than the limit in Company settings is no longer offered. Agree who
confirms or imports the list, and how often.

## C. Go live

**Setup > Before real customers call** has ten checks. Four are proven by records (a real phone call,
lookups on it, a visit confirmed by staff, a handover). Six need a person to sign off: sound and
interruption, refusal to invent, legal wording, agreements, brand check and a restored backup. The
**Activate** button works only when all are done.

The number is answered whenever Dograh is connected to it, activated or not, so do not publish it
before this point.

## D. Handover to the client

- [ ] Accounts, billing and number are in the client's name
- [ ] The client holds `SECRETS_ENCRYPTION_KEY` and the database owner password in a password manager
- [ ] Your access is a named account, with an end date
- [ ] Agreements signed ([collateral/](collateral/) has starting points)
- [ ] The team has read [SALES_INTELLIGENCE_DASHBOARD_GUIDE.md](SALES_INTELLIGENCE_DASHBOARD_GUIDE.md)

## What to measure in a pilot

| The plan's measure | Where |
| --- | --- |
| Calls answered | Analytics, with your telephone provider's own count for calls that never reached Dograh |
| Qualified leads, visit requests, confirmed visits, transfers | Analytics |
| Unsupported statements: the target is zero | Analytics > Calls to correct |
| Matching accuracy | Salespeople check a sample of calls each week: call > Properties |
| Speed and interruption | Dograh's call trace |
| Customer experience | Ask buyers after the visit |

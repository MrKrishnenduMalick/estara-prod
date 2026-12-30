# ESTARA

**Autonomous Real Estate Sales Department**, by BILEKSA.

ESTARA handles the customer journey from the first property enquiry to a qualified site-visit request. It is designed to understand each buyer as an individual, hold natural context-aware conversations, match verified properties to real needs, explain trade-offs, handle concerns, remember the customer's decision context and keep the developer's sales operation up to date.

ESTARA is not a fixed-script voice bot or a CRM with a phone interface. It is a sales system whose voice layer is one channel into its property intelligence, customer context, sales workflow and operational controls.

## Product standards

- **Natural, adaptive conversation:** no fixed question sequence or target call duration. The caller sets the pace; a useful conversation may be brief or continue for 15–30 minutes within the configured safety limit.
- **Customer-specific reasoning:** connect stated needs, profession when relevant, commute, household requirements, budget, timing and objections. Never infer income or personal circumstances from a job title.
- **Evidence-led recommendations:** prices, availability, dimensions, amenities, payment terms and project claims must come from current approved records or tools.
- **Honest value comparison:** explain why a more expensive option may or may not fit. Ask before exploring a higher budget; never manufacture urgency, returns or guarantees.
- **Persistent context:** preserve customer facts, uncertainty, preferences, concerns, discussed properties and agreed next steps across calls.
- **Reliable execution:** persist leads, prevent duplicate actions, recover failed jobs and make site-visit requests with clear staff confirmation boundaries.
- **Enterprise controls:** tenant isolation, client-owned infrastructure, encrypted credentials, access control, consent, audit and monitoring.

## Architecture

| Component | Technology | Responsibility |
| --- | --- | --- |
| Voice orchestration | Dograh | Real-time speech turns, interruption and call workflow |
| Speech recognition | Deepgram Nova-3 | Transcription |
| Voice LLM | Groq primary + Groq fallback | Live conversational reasoning |
| Speech generation | Rumik Silk Mulberry via ESTARA bridge | Natural voice output |
| Business backend | Python, FastAPI | Customer, property, sales and workflow rules |
| Dashboard | Next.js static export | Sales and operations workspace |
| Data | PostgreSQL / Supabase, pgvector, pg_trgm | Workspace-scoped business records and search |

The ESTARA backend remains the system of record. Dograh calls authenticated ESTARA tools; it does not receive database credentials. Each client deployment and its infrastructure remain under that client's ownership.

## Run locally

You need Docker and Python 3.

```bash
python scripts/start.py
```

On first run, the launcher creates private local settings and prints the one-time owner password. It starts the database, API, worker and dashboard, then waits for the API health check. It does not reset existing data or manage the separately running Dograh service.

Open <http://localhost:3080/login>. For setup details, see [docs/LOCAL_INSTALL.md](docs/LOCAL_INSTALL.md).

## Connect live voice

Open **Setup** in the dashboard or follow [docs/DOGRAH_SETUP.md](docs/DOGRAH_SETUP.md). The live voice stack requires Dograh, Deepgram, Rumik Mulberry and two enabled Groq keys: primary and fallback.

## Trust boundaries

- The agent must not invent prices, availability, dates, sizes, amenities, discounts, neighbourhood conditions or investment outcomes.
- A sold unit or a unit with stale/unconfirmed pricing must not be presented as available.
- ESTARA requests a site visit; the developer's authorised staff confirm it.
- Customer and property data remain isolated by client workspace.
- Recording is off by default and requires the configured consent flow.
- The current product handles inbound calls; outbound calling is not included.

After a call, the transcript can be checked against available evidence and unsupported claims flagged. Post-call checking does not guarantee that every spoken answer was correct.

## Documentation

| Area | Guide |
| --- | --- |
| Product and sales operation | [Sales Intelligence Dashboard](SALES_INTELLIGENCE_DASHBOARD_GUIDE.md) |
| Client onboarding | [Client onboarding](CLIENT_ONBOARDING_GUIDE.md) |
| Voice setup and keys | [Dograh setup](docs/DOGRAH_SETUP.md), [LLM keys](LLM_PROVIDER_AND_KEY_MANAGEMENT.md) |
| Installation and deployment | [Local install](docs/LOCAL_INSTALL.md), [deployment](docs/DEPLOYMENT.md), [environment variables](docs/ENVIRONMENT_VARIABLES.md) |
| Security and privacy | [Security](docs/SECURITY.md), [privacy and retention](docs/PRIVACY_AND_RETENTION.md) |
| Verification | [Live-call checklist](docs/LIVE_CALL_CHECKLIST.md), [test report](TEST_REPORT.md), [known limitations](KNOWN_LIMITATIONS.md) |
| Engineering | [Architecture](docs/ARCHITECTURE.md), [testing](docs/TESTING.md), [changelog](CHANGELOG.md) |

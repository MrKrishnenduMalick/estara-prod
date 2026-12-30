# ESTARA product quality and verification matrix

This matrix reflects the current product direction. It replaces the older locked-plan checklist, whose model fallback and call-duration assumptions no longer match the product.

| Area | Required capability | Current implementation direction | Verification still required |
| --- | --- | --- | --- |
| Product identity | Autonomous Real Estate Sales Department, not a CRM or scripted voice bot | README and implementation report updated | Product walkthrough with developer sales teams |
| Conversation | Natural, adaptive dialogue; no fixed question order or target duration | Dograh prompt v2 updated | Real 15–30 minute calls, interruption and native-speaker review |
| Customer understanding | Connect purpose, budget, profession where relevant, commute, household needs, preferences and concerns | Lead/profile and call-context tools exist; prompt updated | Verify capture, correction and context continuity in real calls |
| Property matching | Match actual customer needs against current inventory | Authenticated property search and detail tools | Real inventory tests, stale-price and unavailable-unit tests |
| Value-based selling | Explain trade-offs; explore higher budget only with permission | Prompt rules updated | Human review of varied budget and objection scenarios |
| Truthfulness | Never invent property, neighbourhood, safety, financial or investment facts | Tool-grounded prompt and post-call claim checks | Live model adherence tests; post-call review cannot prevent every spoken error |
| Memory | Preserve customer context across turns and returning calls | Workspace-scoped lead and call records | Long-call and repeat-caller scenario tests |
| Sales workflow | Follow-up, concern logging, callback and site-visit request | Backend tools and dashboard | Verify end-to-end with real developer staff |
| Voice stack | Dograh, Deepgram Nova-3, Groq primary + Groq fallback, Rumik Mulberry | Provisioning code and setup guide | Real provider credentials, audio quality and failure tests |
| Long-call policy | Support useful 15–30 minute conversations within a safety ceiling | Default maximum changed to 30 minutes; handover threshold changed | Confirm Dograh runtime accepts the configuration and complete live calls |
| Reliability | No lost leads, idempotent actions, recoverable failures | Existing retry, idempotency and workspace controls | Load, concurrency, outage and recovery tests |
| Enterprise security | Client-owned infrastructure, workspace isolation, protected credentials and audit | Existing workspace/RLS/security architecture | Independent security assessment and client deployment review |
| Business impact | Improve qualified site visits and reduce routine sales workload | Analytics and sales records provide a basis for measurement | Establish baseline and measure real conversion; no uplift claimed yet |

## Verification status

The historical [test report](TEST_REPORT.md) describes an earlier run and is not evidence that the latest changes pass. The current GitHub Actions workflow must complete against the latest commit. Real provider, live-phone, security and sales-conversion validation remain separate production gates.

No percentage improvement, conversion uplift, SLA or human-sales superiority is claimed until measured with representative customers and independently reviewable evidence.

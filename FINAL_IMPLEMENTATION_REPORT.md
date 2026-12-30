# ESTARA product and implementation status

## Product definition

**ESTARA is an Autonomous Real Estate Sales Department.** It is intended to manage the customer journey from the first enquiry through understanding, verified property matching, contextual sales conversations, objection handling, follow-up and qualified site-visit requests.

The product is not defined as a CRM or a scripted voice agent. The CRM and voice channel support the sales system; they are not the product's full value.

## Required customer experience

- Conversations are generated from the customer's words and context, not a fixed script or question sequence.
- The agent understands the buyer's purpose, budget, location, profession where relevant, commute, household needs, timing, preferences and concerns.
- It connects details across a conversation and across returning calls.
- It explains property fit and trade-offs using verified project and unit data.
- It explores a higher budget only with the customer's permission and a defensible value comparison.
- It can sustain a detailed conversation when useful, without stretching a short enquiry or rushing an interested buyer.
- It respects the caller's autonomy and hands off legal, negotiation, complaint and unverified matters to authorised staff.

## Engineering architecture

| Layer | Current direction |
| --- | --- |
| Voice orchestration | Dograh |
| STT | Deepgram Nova-3 |
| Live voice LLM | Groq primary and Groq fallback |
| TTS | Rumik Silk Mulberry through the ESTARA bridge |
| Business and sales logic | ESTARA FastAPI backend |
| System of record | Client workspace database |
| Operations | Dashboard, worker, audit and monitoring |

Each client's production services, credentials, billing, database, storage and deployment must remain under that client's ownership. No shared VPS model is introduced.

## Current implementation facts

The repository contains inbound voice provisioning, eight authenticated sales tools, customer and lead records, property search, concern logging, callback and site-visit request workflows, workspace isolation and a dashboard. These are code-level capabilities; they do not by themselves prove human-level sales quality or production readiness.

The live voice setup requires two enabled Groq keys. The primary and fallback models are configured in the Groq route catalog. Gemini is not the live voice fallback.

## Verification status

The previously committed [test report](TEST_REPORT.md) records a historical test run. The current changes must be judged by the GitHub Actions run for the latest commit and, separately, by real-provider and real-phone testing. No real call quality, 15–30 minute conversation stability, sales conversion uplift or production SLA is claimed until measured.

See [known limitations](KNOWN_LIMITATIONS.md) and the [live-call checklist](docs/LIVE_CALL_CHECKLIST.md) before connecting real customers.

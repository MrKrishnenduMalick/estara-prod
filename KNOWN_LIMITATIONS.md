# Known limitations and production gates

These are explicit limits, not claims that the product has already passed production validation.

## Real-world validation still required

| Area | Required evidence |
| --- | --- |
| Voice quality and latency | Real calls with each supported language, accent and device/network condition |
| Long conversations | Sustained 15–30 minute calls, interruption, recovery and context continuity |
| Conversational sales quality | Human-reviewed calls scored for listening, relevance, accuracy, objection handling and customer experience |
| Property truthfulness | Tests against changing inventory, stale prices, unavailable units and conflicting documents |
| Customer context | Repeat-call tests covering corrections, changed budgets, preferences and consent |
| Scale and reliability | Concurrent-call, provider-failure, webhook-retry, database and worker recovery tests |
| Business outcomes | Qualified lead rate, site-visit request rate, confirmed visit rate and reasons for drop-off |

## Known architecture boundaries

1. Dograh orchestrates the live voice conversation. ESTARA remains the business system of record and exposes authenticated tools; database credentials must never be given to Dograh.
2. Rumik Mulberry speech is served through the ESTARA bridge. If the bridge or its host is unavailable, speech generation may fail.
3. Live voice uses the first two enabled Groq keys in priority order. This is one primary and one fallback connection, not unlimited parallel capacity.
4. The transcript evidence check is post-call. It can flag unsupported claims but cannot guarantee that every spoken statement was correct before it was heard.
5. Dograh webhook authentication relies on the configured bearer credential over HTTPS; verify the exact deployment security settings.
6. A missed call that never reaches Dograh cannot be represented as an ESTARA lead unless another channel captures it.
7. Outbound autonomous calling, guaranteed sales outcomes and automatic legal/financial advice are not product claims.

## Required before production

- Validate local privacy, recording consent, AI disclosure and commercial communication rules for each market with qualified counsel.
- Run independent security testing.
- Validate native-language conversation quality with native speakers.
- Test the full customer-owned deployment and backup/restore process.
- Measure real concurrency, provider costs, call completion and sales conversion before publishing performance claims.

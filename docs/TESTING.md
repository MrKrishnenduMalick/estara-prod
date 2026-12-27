# Testing

Results of this delivery: [TEST_REPORT.md](../TEST_REPORT.md).

## Backend

Needs PostgreSQL 16 with `pgvector`. **The test database is wiped.** The owner must be allowed to
create roles.

```bash
cd backend && . .venv/bin/activate
export TEST_OWNER_URL=postgresql+psycopg://estara:estara@localhost:5432/estara_test
export TEST_DATABASE_URL=postgresql+psycopg://estara_app:estara_app@localhost:5432/estara_test
python -m pytest
ruff check app tests scripts ../scripts
```

Without the two variables the tests use exactly these addresses. The whole suite takes about 10
minutes. To test one area: `python -m pytest tests/test_security.py`.

| File | Covers |
| --- | --- |
| `test_security.py` | Row security for every table through the API and the restricted role; visit confirmation; sign-in, two-step, Supabase tokens; credentials |
| `test_llm_gateway.py` | Keys, order, limits, time-outs, breaker, repeat protection, provider formats |
| `test_dograh.py` | Eight tools, set-up, call start, report, recording, voice bridge |
| `test_platform.py` | Setup, integrations, visits, messages, retention, intelligence, deals |
| Others | CRM, matching, search, imports, conversations, fact rules, from the original project and adapted |

Providers are simulated by local servers in `tests/fakes.py`. No test contacts the internet.

## Dashboard

```bash
cd frontend && npm ci && npm run typecheck && npm run lint && npm run build
```

## Browser

With the API and dashboard running on a **demo** workspace. Start that API with
`MFA_REQUIRED_ROLES=` (empty), because a script cannot use an authenticator app:

```bash
cd e2e && npm ci && npx playwright install chromium
ADMIN_EMAIL=… ADMIN_PASSWORD=… npm test
```

## Conversations without a phone

```bash
python scripts/run_scenarios.py       # the scripted caller library, through the same rules
python scripts/run_evaluation.py      # search quality, understanding, fact rules
```

They measure ESTARA's rules, not a language model or a voice.

## With real services

| Command, in `backend` | Needs |
| --- | --- |
| `LIVE_DOGRAH_URL=… LIVE_DOGRAH_KEY=… python -m pytest tests/test_live_dograh.py` | A test Dograh. Add `LIVE_DOGRAH_MODELS=1` with real provider keys |
| `python scripts/check_dograh_contract.py` | Dograh's source code |
| `python scripts/replay_with_dograh.py` | Both running; makes a call without audio |

Then work through the [live-call checklist](LIVE_CALL_CHECKLIST.md) by hand.

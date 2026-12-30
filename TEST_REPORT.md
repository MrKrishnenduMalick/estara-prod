# Historical test report

> This is a snapshot of an earlier repository state. It is retained as historical evidence only; it does not validate the December 2026 product-direction changes. Check the latest GitHub Actions run and repeat the live-call checklist before relying on these results.

Run in December 2026 on Linux: Python 3.13, Node 22, PostgreSQL 16 with pgvector, Chrome. The backend
suite, dashboard build, browser suite and secret check were run on a clean extract of the ZIP, with fresh
installs. Only this report was edited afterwards.

**In short:** the tests that can run without your accounts pass, apart from one small known miss in the
evaluation. **No phone call, no paid provider
and no live Supabase project has been used.**

## 1. Automated tests

| Check | Command | Result |
| --- | --- | --- |
| Backend | `cd backend && python -m pytest` | **273 passed, 0 failed, 1 skipped** |
| Style | `ruff check app tests scripts ../scripts` and `ruff format --check app tests` | No findings |
| Dashboard types | `cd frontend && npm run typecheck` | No errors |
| Dashboard lint | `npm run lint` | No errors |
| Dashboard build | `npm run build` | Succeeds |
| Browser, on demo data | `cd e2e && npm test` | 20 passed, 0 failed, 0 skipped |
| Decision library | `python scripts/run_scenarios.py` | 5,500 run, 5,500 passed |
| Evaluation | `python scripts/run_evaluation.py` | 73 of 73 answers supported by evidence; 129 of 130 decisions as expected. One known miss, below |
| Secrets | `python3 scripts/check_secrets.py` | No credentials found |

The backend suite was run in three parallel parts, each on its own empty database. One part
first stopped because all three were creating the same database role at the same moment; started again by
itself, it passed. The skipped test is
the real-Dograh one, which was run separately (section 2).

The original project had 165 passing tests. Tests of Vapi, which the plan removes, were replaced by
tests of Dograh, integrations and keys. The others were kept and adapted to workspaces.

**The one miss.** A caller speaks Bengali, then writes one sentence in Latin letters. ESTARA stays with
Bengali; the case expects "romanised Bengali". The original project does the same. In a spoken call there
is no difference, so it was left as it is and still counts as a miss.

**Changed after a first run.** Eight of the 5,500 failed at first: two whole Hinglish sentences were taken
for English. The original project has the same fault; it is fixed here, with a new test. One evaluation case
expected the old visit state "accepted", which the plan does not have. It now expects that no visit exists
until the buyer picks a time.

The decision library and the evaluation test ESTARA's rules with scripted sentences. They do not measure
a language model, a voice or sales results.

## 2. Integration tests with stand-ins

These are part of the backend result above. A local server answers as each provider's documentation says.

| Area | Result | Not proven |
| --- | --- | --- |
| Groq, Gemini, OpenAI formats, limits, faults, fallback | Passed | Real answers and limits |
| Rumik speech through the bridge | Passed | Real sound |
| Deepgram, Twilio, Telnyx, Vobiz connection checks | Passed | Real accounts |
| WhatsApp, Twilio and email sending, replies, STOP | Passed | Real delivery |
| Supabase sign-in tokens, with two-step level | Passed | A live project |
| Whole call: ring, eight tools, report, dashboard | Passed | A voice on the line |

**With a real Dograh 1.55.0 server**, run locally without speech keys:

| Check | Result |
| --- | --- |
| `pytest tests/test_live_dograh.py`: ESTARA creates, updates and reads back the agent | 1 passed |
| The same with `LIVE_DOGRAH_MODELS=1`: the voice setup is accepted | 1 passed. Dograh's own check of the provider keys was bypassed on this test server, because there were no real keys |
| `scripts/check_dograh_contract.py`: everything ESTARA sends, through Dograh's validation | 6 of 6 |
| `scripts/replay_with_dograh.py`: Dograh's code looks up the caller, makes all eight tool calls and sends the report twice | Passed; the second report was ignored as a repeat |

In that replay a tool call took 41 to 85 ms, on one computer with 2,900 units and no network between.
Your installation will differ, and this is not the delay a caller hears.

## 3. Other checks done by hand

| Check | Result |
| --- | --- |
| Upgrade of a database filled by the original project | 40 leads, 31 calls and 2,900 units kept; 7 confirmed visits returned to "requested", as intended |
| Backup and restore | Same counts and 118 rules afterwards; the restricted role still sees nothing without a workspace |
| Recording in Chrome: play, download | Works, with a test tone in place of a call |
| Every page on desktop and phone size | No errors |

## 4. Not run: needs external credentials

Real Deepgram, Groq, Gemini, OpenAI, Rumik, Twilio, Telnyx, Vobiz, WhatsApp and email accounts; Docker
images (Docker Hub could not be reached here); the CI workflow on GitHub; Cloudflare; a public tunnel; a
server.

## 5. Not run: needs real phone calls

Sound quality, delay, interruption under 250 ms, 15 stable minutes, transfer to a person, languages,
whether the model follows its instructions, a real recording. Follow
[docs/LIVE_CALL_CHECKLIST.md](docs/LIVE_CALL_CHECKLIST.md).

## 6. Not run: needs a live Supabase project

Migrations with Supabase's own roles, staff invitation and sign-in, two-step sign-in, the private bucket.
Follow the checks in [docs/SUPABASE_SETUP.md](docs/SUPABASE_SETUP.md).

## How to repeat

[docs/TESTING.md](docs/TESTING.md).

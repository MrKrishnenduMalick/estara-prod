# Architecture

```
Buyer's phone
   |
Telephone provider (Twilio, Telnyx, Vobiz or a local one)
   |
Dograh ............ audio, turn-taking, interruption; Deepgram, Groq primary/fallback, Rumik
   |                (Rumik through ESTARA's voice bridge, see below)
   |  https, with a token for one company
   v
ESTARA API ........ lookups, CRM, matching, visits, call records, fact check
   |        \
   |         worker: retries, follow-up messages, retention
   v
PostgreSQL ........ one set of tables, rows separated by workspace_id and forced RLS
   ^
   |
Dashboard ......... static files in the browser; talks only to the ESTARA API
```

Dograh owns the live audio. ESTARA owns every fact, record, permission and confirmation. If Dograh
disappeared, no business record would be lost.

## One call, step by step

1. **It rings.** Dograh calls `POST /api/dograh/pre-call`. ESTARA creates the call, contact and
   lead before anyone speaks, and returns the greeting (with the AI disclosure) and what is already
   known about a returning caller.
2. **The conversation.** Dograh runs the language model with ESTARA's instructions
   (`app/voice/prompt.py`). For any fact the model must call one of eight lookups,
   `POST /api/dograh/tools/{name}`.
3. **It ends.** Dograh calls `POST /api/dograh/call-completed`. The delivery is stored first and
   answered at once; then the transcript (and the recording, if allowed) is fetched. A repeated
   delivery is counted, not applied. A failed one is retried by the worker.
4. **The record.** `app/intel` builds the call record: requirements marked as said, guessed,
   conflicting or unknown; readiness with reasons; matches and rejections; questions, promises and
   concerns linked to transcript lines; and suggested next actions. The transcript is checked
   against the lookups and the inventory.
5. **People decide.** Staff confirm the visit and accept, edit or dismiss each suggestion.

## The eight lookups

| Lookup | Saves | Returns |
| --- | --- | --- |
| `get_project_info` | | Facts, answers from verified documents, evidence ids |
| `search_units` | | Units that meet every requirement, with reasons, or an honest "no match" |
| `get_visit_slots` | | Free times |
| `create_or_update_lead` | yes | What is still unknown, what was only guessed |
| `request_site_visit` | yes | A visit in state `requested`, never confirmed |
| `log_concern` | yes | Verified points to answer with |
| `create_callback_task` | yes | A task, and whether a transfer is allowed |
| `schedule_followup` | yes | A task, and a message if the buyer agreed to one |

Every lookup has a strict input schema, a token that belongs to one company, a time limit
(4.5 s by default), and a log entry. The five that save are safe to repeat: Dograh sends no id for
a tool call, so ESTARA recognises a repeat by call, tool and arguments. A failure returns a
sentence the agent can say and the rule "do not guess".

**Evidence ids** name the record behind a fact, for example `unit:EST-AE-DXB-0012@20261227T101500`
(the unit as last changed at that moment) or `doc:<id>:v3#12` (passage 12 of version 3).

## Claim Guard

1. **Instructions**: facts only from lookups; no discount, promise or confirmation of its own.
2. **Lookups**: only live, recently confirmed units and verified documents; explicit
   `not_confirmed` and `no_match` answers.
3. **After the call**: prices, availability, dates, offers and guarantees said by the agent are
   compared with the records. Unsupported ones are flagged on the call and in the to-do list.

Layer 3 works after the event. Dograh's pipeline has no place for ESTARA to check a sentence before
it is spoken; the locked plan accepts this (section 14). In ESTARA's own typed demo conversation,
replies are checked before they are shown.

## The voice bridge

Dograh has no Rumik provider. It can speak through any OpenAI-compatible speech address, so ESTARA
offers one (`/api/voice/tts/v1/audio/speech`), calls Rumik Silk Mulberry, and streams back the same
24 kHz mono PCM audio. This adds one network hop to each spoken sentence; measure it on your
installation.

## Code map

| Folder in `backend/app` | Contents |
| --- | --- |
| `dograh/` | Lookup contract and handlers, call webhooks, agent set-up in Dograh, call policy |
| `voice/` | Agent instructions, transcript fact check, voice bridge |
| `llm/` | Language-model gateway: keys, routes, retries, fallback, adapters |
| `providers/` | Every connectable service, its fields and its test; encrypted storage; message senders |
| `intel/` | Call record, requirements, readiness, suggested actions |
| `properties/`, `imports/`, `geo/` | Matching with hard constraints, freshness, CSV import, distances |
| `visits/`, `crm/`, `memory/`, `followups/`, `recordings/` | Site visits, leads and deals, buyer memory, messages, recordings |
| `knowledge/`, `rag/` | Approved documents and search over them |
| `engine/`, `sim/`, `scenarios/`, `evals/` | Decision engine kept from the original project, the typed demo, and its test library |
| `workspace.py`, `db.py`, `auth.py`, `secretbox.py`, `dbguard.py`, `provision.py`, `worker.py` | Companies, sessions, sign-in, encryption, safety checks, operator commands, background work |

`frontend/src/app/app` has one folder for each dashboard page; `components/Intel.tsx` holds the
shared intelligence panels.

## Decisions worth knowing

- **One application, many companies.** A company is a row in `workspaces`. The same code also runs
  as a dedicated installation for one client; nothing is rebuilt.
- **The application cannot bypass isolation.** It connects as `estara_app`, which owns no table.
  Links between tables include `workspace_id`, so a row cannot point at another company's record.
- **Client credentials live in the database, encrypted**, not in environment variables, so a
  client can be connected without touching the server.
- **Confirmation is a database rule.** A trigger refuses `confirmed` unless the signed-in user is
  staff of that company, and writes the history and audit rows itself.

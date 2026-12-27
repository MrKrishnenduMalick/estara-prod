# Requirement compliance matrix

Every requirement of the *ESTARA Final Locked Plan v2.1* ("Plan") and the master development prompt
("Prompt"), with its section.

| Status | Meaning |
| --- | --- |
| **PASS** | Implemented and verified here by a test or check that ran |
| **PARTIAL** | Implemented, not fully verified |
| **BLOCKED** | Needs external credentials, infrastructure or a person |
| **FAIL** | Not implemented, or a test failed |

"Verified here" means on a local machine, with local stand-ins for paid providers. Anything that also
needs the real provider is PARTIAL, and the real check is listed as BLOCKED under
[Live verification](#live-verification). Test names are functions in `backend/tests`; "browser" is
`e2e/run.mjs`. Results: [TEST_REPORT.md](TEST_REPORT.md).

**Result: 76 PASS, 24 PARTIAL, 13 BLOCKED, 0 FAIL.** The BLOCKED and PARTIAL rows mean that this is
not yet proven for real customers.

## Voice architecture

| # | Requirement | Source | Status | Evidence, and what is missing |
| --- | --- | --- | --- | --- |
| V1 | Dograh is the voice orchestrator; Vapi and Pipecat paths removed | Plan 1, 4; Prompt 6 | PASS | `test_setup_against_a_real_dograh` on Dograh 1.55.0; no Vapi code left |
| V2 | Deepgram Nova-3 listens | Plan 12 | PARTIAL | Set in the agent and accepted by Dograh's validation. Not used with a real key |
| V3 | Groq Llama 3.3 70B first, not silently replaced | Plan 12; Prompt 5.1 | PARTIAL | `test_locked_models_are_the_default`, `test_changing_the_locked_model_needs_approval`. **Groq has shut the model down for ordinary accounts: your decision is needed** |
| V4 | Gemini as fallback | Plan 12 | PARTIAL | In the gateway and in Dograh's own fallback setting. Not used with a real key |
| V5 | Rumik Silk Mulberry speaks, PCM mono 24 kHz | Plan 12 | PARTIAL | Dograh lacks Rumik, so ESTARA bridges them: `test_rumik_speaks_for_dograh`. Not heard with a real key |
| V6 | Dograh owns audio, turns, interruption and streaming | Plan 4 | PASS | ESTARA has no audio pipeline; it only turns text into Rumik speech |
| V7 | ESTARA is the system of record | Plan 8; Prompt 6 | PASS | `test_one_inbound_call_from_ring_to_dashboard` |
| V8 | Telephone provider for each market, with a second adapter | Plan 12, 19 | PARTIAL | Twilio, Telnyx, Vobiz, custom; tested against stand-ins. Switching carrier is manual |
| V9 | Browser "Talk to it" as backup | Plan 11 | PARTIAL | Page loads Dograh's widget; the text version is tested in the browser. No spoken browser call made |
| V10 | Up to 15 minutes, offer a person at 10 to 12, no hard cut | Plan 7; Prompt 16 | PARTIAL | `test_a_long_call_is_steered_not_cut`; Dograh's limit set to 16 minutes. No 15-minute call made |
| V11 | Greeting says it is an AI, and about transcription or recording | Plan 5, 9 | PASS | `test_settings_rules`: the wording cannot remove either |
| V12 | Tool time-outs, safe answers when a tool fails | Prompt 16 | PASS | `test_a_slow_tool_is_cut_off`, `test_a_failing_tool_answers_safely` |
| V13 | Speech provider errors during a call | Prompt 16 | PARTIAL | Handled by Dograh; the bridge reports errors to it. Not provoked on a live call |
| V14 | Repeated webhooks, network recovery | Plan 8; Prompt 16 | PASS | `test_a_repeated_report_is_applied_once`, `test_a_failed_report_is_retried_by_the_worker` |
| V15 | Context kept across transfer and callback | Plan 7 | PASS | `test_transfer_or_callback`, `test_a_returning_caller_is_recognised` |
| V16 | Measure real delay, invent no figures | Prompt 16 | PASS | Lookup times are measured and shown; speech delay is left to the live test |
| V17 | Incoming calls only | Plan 6, 19 | PASS | No code places a call |

## Tools and Claim Guard

| # | Requirement | Source | Status | Evidence |
| --- | --- | --- | --- | --- |
| T1 | The eight tools: `get_project_info`, `search_units`, `get_visit_slots`, `create_or_update_lead`, `request_site_visit`, `log_concern`, `create_callback_task`, `schedule_followup` | Plan 13; Prompt 11 | PASS | `test_the_contract_is_the_locked_one`; all eight called by Dograh's own code |
| T2 | Strict input | Prompt 11 | PASS | `test_strict_inputs` |
| T3 | Authentication, authorization, workspace isolation | Prompt 11 | PASS | `test_only_a_valid_token_gets_in`, `test_a_token_only_reaches_its_own_workspace`, `test_another_callers_lead_is_refused` |
| T4 | Evidence identifiers | Plan 13 | PASS | `test_one_inbound_call_from_ring_to_dashboard` |
| T5 | Writes happen once; execution log | Prompt 11 | PASS | `test_repeated_writes_happen_once`; Calls > What the agent looked up |
| T6 | Contact and call record before the AI speaks | Plan 5 | PASS | `test_one_inbound_call_from_ring_to_dashboard` |
| T7 | Layer 1: facts only from tools | Plan 14 | PARTIAL | In the agent's instructions. Whether the model obeys needs real calls |
| T8 | Layer 2: verified data or an explicit "not confirmed" | Plan 14 | PASS | `test_nothing_matches_is_said_plainly`, `test_stale_or_sold_units_are_never_offered` |
| T9 | Layer 3: transcript checked after the call, unsupported claims flagged | Plan 14 | PASS | Browser: an invented discount is flagged; `test_evaluation.py` |
| T10 | Pre-speech gate when ESTARA's own model path is used | Plan 14 | PASS | The answer validator, kept from the original; `test_evaluation.py` |
| T11 | Unknown information: say so, offer a person | Prompt 12 | PASS | `test_transfer_or_callback`, `test_nothing_matches_is_said_plainly` |

## Language-model gateway

| # | Requirement | Source | Status | Evidence |
| --- | --- | --- | --- | --- |
| L1 | Any number of keys, no fixed limit | Prompt 5 | PASS | `test_twelve_keys_are_tried_in_priority_order` |
| L2 | Groq, Gemini, OpenAI, other compatible providers | Prompt 5.1 | PARTIAL | Adapters tested against stand-ins, not real services |
| L3 | Name, order, enable, test, health, last use and failure, limits, remove, replace, model | Prompt 5.2 | PASS | `test_keys_through_the_dashboard`; browser |
| L4 | Masked only | Prompt 5.2, 5.4 | PASS | Browser; `test_typed_secrets_never_come_back_in_errors` |
| L5 | Fallback: next key, next provider, controlled error | Prompt 5.3 | PASS | `test_falls_back_to_gemini_when_groq_is_spent`, `test_everything_down_gives_a_controlled_error` |
| L6 | Backoff with jitter, Retry-After, circuit breaker | Prompt 5.3 | PASS | `test_retry_after_is_respected`, `test_the_breaker_opens_and_closes` |
| L7 | Failure classes, time-outs, no endless or useless retries | Prompt 5.3 | PASS | `test_classification`, `test_invalid_requests_are_not_retried_anywhere`, `test_a_timeout_is_not_repeated_on_the_same_key` |
| L8 | No duplicate charge | Prompt 5.3 | PASS | `test_repeating_a_request_does_not_pay_twice` |
| L9 | Conversation and tools survive a change of provider | Prompt 5.3 | PASS | `test_a_conversation_with_tools_survives_a_change_of_provider`, `test_tools_only_go_to_models_that_support_them` |
| L10 | Request tracing | Prompt 5.3 | PASS | API keys > Recent requests |
| L11 | Shared quotas not presented as extra capacity | Prompt 5 | PASS | `test_keys_sharing_a_quota_rest_together` |
| L12 | Encrypted, workspace-scoped, administrators only, rotation, revocation | Prompt 5.4 | PASS | `test_secrets_are_bound_to_workspace_and_purpose`, `test_only_administrators_reach_keys`, `test_master_key_can_be_rotated` |
| L13 | All ESTARA model work goes through the gateway | Prompt 5.4 | PASS | Only `app/llm/adapters.py` contacts model providers |
| L14 | Ten keys during a live call | Prompt 5 | PARTIAL | Dograh takes one key for each provider, so a live call uses the first of each. The Plan assigns the 10-slot gateway to backend tasks |

## Sales agent and intelligence

| # | Requirement | Source | Status | Evidence |
| --- | --- | --- | --- | --- |
| S1 | Capture the listed customer facts | Prompt 7.1 | PASS | Fields and sources in `intel/build.py`; `test_platform.py`, `test_sales_intelligence.py` |
| S2 | Do not ask twice; stated, inferred, unknown and conflicting kept apart | Prompt 7.1, 8.2 | PASS | `test_guesses_are_never_stored_as_facts`, `test_a_returning_caller_is_recognised` |
| S3 | Natural, respectful, skilled conversation | Prompt 7.2 | PARTIAL | Instructions and tool guidance are there. Only real conversations can judge it |
| S4 | Several languages; one English word does not switch | Prompt 7.2 | PARTIAL | Language rule tested in the engine and in the instructions. Not heard |
| S5 | Customer profile | Prompt 8.1 | PASS | Browser; `records.py` |
| S6 | Readiness indicators with reasons, no bare score | Prompt 8.3 | PASS | "How the score is made up" lists every point |
| S7 | Concerns: exact words, context, category, resolved, evidence, person needed, suggested reply | Prompt 8.4 | PASS | Browser; `test_one_inbound_call_from_ring_to_dashboard` |
| S8 | Discussed, matched, rejected, with reasons and availability evidence | Prompt 8.5 | PASS | Same |
| S9 | Full transcript with speakers and times; moments, questions, promises | Prompt 8.6 | PASS | Times appear if Dograh supplies them |
| S10 | Suggested actions with reasons; accept, edit, dismiss | Prompt 8.7 | PASS | Browser |
| S11 | Complete journey | Prompt 8.8 | PASS | Browser |
| S12 | Model reading cannot invent quotes; works without a model | Prompt 7.3 | PASS | `test_the_reading_can_only_quote_what_was_said`, `test_without_a_model_the_record_is_still_built` |
| S13 | Reading quality with a real model | Prompt 8 | BLOCKED | Needs a key and real calls; review the first 50 |

## CRM, inventory, visits, follow-up

| # | Requirement | Source | Status | Evidence |
| --- | --- | --- | --- | --- |
| C1 | Contacts, contact points, leads, sources, pipelines, stages, deals, tasks, meetings, activities, consents | Plan 6; Prompt 10 | PASS | `test_crm_visits_sim.py`, `test_a_deal_moves_the_enquiry`; browser |
| C2 | Projects, units, prices, availability, status history, possession, amenities, approved documents | Plan 6; Prompt 10 | PASS | `test_imports.py`, `test_knowledge.py` |
| C3 | CSV import: mapping, validation, duplicates, errors, preview, history | Prompt 10 | PASS | `test_imports.py`; browser |
| C4 | Only available, recently confirmed units that meet hard limits; honest no-match | Plan 8 | PASS | `test_stale_or_sold_units_are_never_offered`; browser |
| C5 | Visit states and staff-only confirmation, in the database and the API | Plan 6, 19; Prompt 13 | PASS | `test_database_refuses_confirmation_without_staff`, `test_api_refuses_confirmation_without_the_right` |
| C6 | `confirmed_by_user_id` and audit trail | Plan 8 | PASS | Same |
| C7 | Slots, locking, capacity | Plan 6, 8 | PASS | `test_slots_cannot_be_overbooked_in_the_database`, `test_two_callers_cannot_take_the_last_place` |
| C8 | Email, WhatsApp templates, SMS in US and Australia | Plan 6; Prompt 18 | PARTIAL | `test_sending_replies_and_silence`, `test_whatsapp_replies`, `test_twilio_delivery_reports_and_replies` with stand-ins; nothing really sent |
| C9 | Consent, opt-out, limits, person after no reply | Plan 6; Prompt 18 | PASS | `test_no_message_without_agreement`, `test_failures_retry_then_go_to_a_person` |
| C10 | Buyer defers: date captured, message and task scheduled | Plan 5 | PASS | `test_deciding_later` |

## Recording, privacy, retention

| # | Requirement | Source | Status | Evidence |
| --- | --- | --- | --- | --- |
| R1 | Off by default; needs a confirmation to turn on | Plan 9; Prompt 9 | PASS | Browser; `test_recording_needs_the_switch_and_a_yes`. Dograh's own storage must be set too |
| R2 | Kept only with consent | Plan 9 | PASS | Same test, and a database rule |
| R3 | Play, download, delete by role; private; logged | Prompt 9 | PASS | Tests; played and downloaded in Chrome |
| R4 | Duration, times, link to call and lead, status; never pretends one exists | Prompt 9 | PASS | `test_a_file_that_is_not_audio_is_refused` |
| R5 | A real recording from Dograh | Prompt 9 | BLOCKED | Needs a real call |
| R6 | 90 days, 12 months, 24 months | Plan 9 | PASS | `test_old_transcripts_are_removed` and database limit |
| R7 | Disclosure and consent for each market | Plan 9; Prompt 22 | PARTIAL | Configurable; wording needs a lawyer |
| R8 | Controller and processor documents; legal review listed | Plan 9; Prompt 22 | PARTIAL | Templates in `collateral/`, points in `docs/PRIVACY_AND_RETENTION.md` |

## Security and separate clients

| # | Requirement | Source | Status | Evidence |
| --- | --- | --- | --- | --- |
| X1 | `workspace_id` and forced row security on every client table | Plan 8, 19 | PASS | `test_every_client_table_has_forced_rls_and_a_workspace` |
| X2 | Restricted role: owns nothing, cannot bypass | Plan 8 | PASS | `test_the_app_role_is_restricted` |
| X3 | Cross-workspace read, update, delete refused | Prompt 15 | PASS | `test_cross_workspace_read_update_delete_insert` |
| X4 | Supabase sign-in | Plan 12; Prompt 15 | PARTIAL | `test_supabase_sign_in` with simulated tokens |
| X5 | Two-step sign-in | Plan 12 | PASS | `test_two_step_sign_in`. Supabase's own version: see X4 |
| X6 | Webhook signatures | Prompt 15 | PASS | WhatsApp and Twilio verified. Dograh offers none; a token over https is used |
| X7 | Rate limits, validation, session security | Prompt 15 | PASS | `test_code_guessing_is_limited`, `test_sign_out_everywhere` |
| X8 | Append-only audit log | Plan 6 | PASS | `test_audit_log_is_append_only` |
| X9 | Private storage | Plan 6 | PARTIAL | Local folder tested; Supabase bucket not used live |
| X10 | Backup and recovery | Prompt 15 | PASS | Restored here; counts and rules matched. Repeat on your installation |
| X11 | Cloudflare WAF and rate limits | Plan 12 | BLOCKED | Rules in `docs/TUNNEL.md`; needs your account |
| X12 | Separate users, data, credentials and settings for each client | Prompt 14 | PASS | `test_a_new_client_starts_clean` |
| X13 | Client-owned installation without redesign | Plan 10; Prompt 14, 21 | PARTIAL | Settings only; no server was set up |

## Dashboard, onboarding, integrations

| # | Requirement | Source | Status | Evidence |
| --- | --- | --- | --- | --- |
| D1 | All listed sections; the existing dashboard kept | Plan 19; Prompt 19 | PASS | Browser opens every page |
| D2 | Good on a phone; no script errors | Prompt 19 | PASS | Browser |
| D3 | Technical settings kept from ordinary users | Prompt 4, 19 | PASS | Browser: salespeople do not see administration |
| D4 | Guided setup and activation list | Prompt 4 | PASS | `test_setup_is_checked_from_facts`; browser |
| D5 | Integrations: configure, test, eight states, errors, rotation | Prompt 4, 17 | PARTIAL | `test_a_connection_from_empty_to_healthy`. Real providers other than Dograh not reached |
| D6 | Usage where the provider's API shows it | Prompt 17 | PARTIAL | Rate limits and ESTARA's own counts; no balances |
| D7 | Analytics from real data | Prompt 20 | PASS | Counted from records. Calls that never reach Dograh are unknown |
| D8 | Demo data and reset | Plan 16, 18 | PASS | Reset ran before each browser run |
| D9 | Reusable for new clients without a rebuild | Prompt 3 | PASS | `python -m app.provision create-workspace` |

## Delivery

| # | Requirement | Source | Status | Evidence |
| --- | --- | --- | --- | --- |
| E1 | Original ZIP untouched, fresh complete project | Prompt 1.2 | PASS | Checksum compared before and after |
| E2 | All documents of section 24 | Prompt 24 | PASS | README lists them; links checked |
| E3 | Demo script, one-pager, pilot agreement, DPA, privacy notice | Plan 16 | PARTIAL | Written; the legal ones need a lawyer |
| E4 | Tests kept and extended, all run | Prompt 23 | PASS | TEST_REPORT. Tests of removed Vapi code were replaced, not only deleted |
| E5 | CI workflows | Prompt 26 | PARTIAL | Written; never run on GitHub |
| E6 | Docker files | Prompt 21 | PARTIAL | Configuration valid; images not built here |
| E7 | No secrets in the ZIP | Prompt 26 | PASS | `scripts/check_secrets.py` on the extracted ZIP |
| E8 | Structured logs, call tracing, provider health | Plan 12 | PASS | `test_logs_are_one_json_object_per_line`; Integrations page |

## Live verification

All need you, your accounts or a lawyer. Steps: [docs/LIVE_CALL_CHECKLIST.md](docs/LIVE_CALL_CHECKLIST.md).

| # | Plan gate | Source | Status |
| --- | --- | --- | --- |
| G1 | D0: real audio, interruption under 250 ms, 15 stable minutes | Plan 16 | BLOCKED |
| G2 | D3: number live, real incoming call end to end | Plan 16, 18 | BLOCKED |
| G3 | Real provider keys for speech, models and messages | Prompt 23 | BLOCKED |
| G4 | Live Supabase project | Prompt 23 | BLOCKED |
| G5 | Transfer to a real person | Plan 18 | BLOCKED |
| G6 | Unconfirmed discount case on a real call | Plan 18 | BLOCKED |
| G7 | Tunnel stable for the demo | Plan 18 | BLOCKED |
| G8 | Agreements approved and signed | Plan 18 | BLOCKED |
| G9 | Brand and trademark check | Plan 18 | BLOCKED |
| G10 | D5: paid pilot and its measures | Plan 16, 17 | BLOCKED |

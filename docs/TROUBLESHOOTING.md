# Troubleshooting

Start with the state and the sentence shown on the **Integrations** card. For server problems, run
`python -m app.provision check` in `backend`.

## Starting

| You see | Cause and fix |
| --- | --- |
| `Could not use the database` | The database is not running, or `DATABASE_URL` / `MIGRATION_DATABASE_URL` is wrong |
| `password authentication failed for user "estara_app"` | The role has another password. Run `init` with the owner that created it, or as administrator `ALTER ROLE estara_app LOGIN PASSWORD '…'` |
| `refusing to start` | Production with an unsafe setting; the message names it |
| `NOTE: extension … is not installed` | It still works, with less: see the note. Install it before the first migration |
| The dashboard says it cannot reach the server | The API is not running, `NEXT_PUBLIC_API_URL` was different when the dashboard was built, or the dashboard's address is missing from `CORS_ORIGINS` |

## Signing in

| You see | Fix |
| --- | --- |
| "That code is not right" | Set the phone's clock to automatic. Each code works once |
| Lost authenticator | An administrator opens **Team > Reset two-step**. With Supabase, remove the factor there |
| "This account has no access to ESTARA" | Add the same email under **Team** |
| "Supabase allows public sign-up" | Turn sign-ups off in Supabase |

## Dograh and calls

| You see | Fix |
| --- | --- |
| Dograh: Temporarily unavailable | Is it running? From Docker use `http://host.docker.internal:8000`, not `localhost` |
| Dograh: Degraded, "did your tunnel address change?" | Update `PUBLIC_BASE_URL`, restart, set up the agent again |
| "Connect these first" | Deepgram, Rumik, a Groq key and a Gemini key are all needed |
| Set-up refused with a provider's message | Dograh tests each key; replace the one it names |
| The agent only says "the team will confirm" | Lookups are failing. **Integrations > Lookups** shows failures. Usually the tunnel or an old token: set up again |
| The agent offers nothing | Units are not confirmed recently. **Projects > Confirm all units**, or import again |
| The agent is silent | Test Rumik and Deepgram. Check that Dograh can open `PUBLIC_BASE_URL` |
| Groq "model does not exist" | The model was shut down for your account: see [the key guide](../LLM_PROVIDER_AND_KEY_MANAGEMENT.md) |
| The call is there but the transcript is not | Wait a minute, then see **Integrations > Finished calls that could not be processed** and choose Try again. On Linux with Docker, see [the note about file storage](DOGRAH_SETUP.md#2-make-both-reachable) |
| Calls stop at 5 minutes | The agent was not set up by ESTARA; Dograh's own default is 300 seconds |
| No recording | Correct unless recording is on **and** the caller said yes **and** Dograh has it switched on |
| A phone number rings but nobody answers | The number has no inbound workflow in Dograh, or Dograh's public address changed |

## Language models

| Health | Meaning |
| --- | --- |
| Rate limited, Quota exhausted | It rests until the time shown; the next key is used |
| Authentication failed | It is skipped until you replace or test it |
| Temporarily unavailable | Three failures in a row; tried again after a pause |

"No usable key" means every key is resting, off or refused. Calls are still saved; the transcript is
read by fixed rules only, and you can choose **Read this call again** later.

## Messages, imports and background work

| You see | Fix |
| --- | --- |
| Message: Blocked | The reason is beside it: no agreement, opted out, or wording not approved |
| Nothing is ever sent, nothing is ever deleted | The worker is not running |
| Import: a column is not recognised | Choose its field in the preview |
| "Price is not a number" | Remove words from the price column; use one currency column |

## Getting help

Send the `X-Request-Id` of the failing request and the log lines with it. Never send `.env`, keys or
customers' details.

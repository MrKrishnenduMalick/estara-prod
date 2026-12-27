# Settings reference

Server settings live in `backend/.env` (start from `backend/.env.example`, or run
`python3 scripts/setup.py`). Restart the API and worker after a change.

**Client credentials do not go here.** Dograh, Deepgram, Groq, Gemini, Rumik, telephone, email and
WhatsApp details are entered in the dashboard and stored encrypted for each company.

"Secret" means: never commit it, never send it by chat or email.

| Setting | Default | What it does |
| --- | --- | --- |
| `ENVIRONMENT` | `development` | `production` turns on strict checks: the API refuses to start with an unsafe setting |
| `LOG_FORMAT` | `json` in production | `text` or `json`, one line per event |

**Database**

| Setting | Default | What it does |
| --- | --- | --- |
| `DATABASE_URL` (secret) | local | How the app connects. Must be the restricted role `estara_app` |
| `MIGRATION_DATABASE_URL` (secret) | same as above | The database owner. Used by migrations and `app.provision` only |

**Secrets**

| Setting | Default | What it does |
| --- | --- | --- |
| `SESSION_SECRET` (secret) | development value | Signs sign-in sessions. 32 characters or more. Changing it signs everyone out |
| `SECRETS_ENCRYPTION_KEY` (secret) | none | Encrypts saved credentials. Required in production. Lose it and those credentials must be entered again |
| `SECRETS_ENCRYPTION_KEYS_OLD` (secret) | none | Earlier keys, comma separated, while rotating |
| `INTERNAL_SECRET` (secret) | none | Allows a scheduler to call `POST /api/internal/work` instead of running the worker. Empty: that address is closed |
| `TOKEN_HOURS` | `10` | How long a sign-in lasts (1 to 24) |

**Addresses**

| Setting | Default | What it does |
| --- | --- | --- |
| `PUBLIC_BASE_URL` | empty | This API's public https address. Dograh and message providers use it |
| `CORS_ORIGINS` | `http://localhost:3080` | Dashboard addresses allowed to call the API |
| `TRUST_PROXY_HEADERS` | `false` | `true` only behind Cloudflare or your own proxy, so visitor addresses are read correctly |
| `ALLOW_PRIVATE_PROVIDER_URLS` | `true` | Allows Dograh on `localhost` or your network. Must be `false` in production |

**Sign-in**

| Setting | Default | What it does |
| --- | --- | --- |
| `AUTH_MODE` | `local` | `supabase` in production; `local` is a built-in password and authenticator code for a demo computer |
| `ALLOW_LOCAL_AUTH_IN_PRODUCTION` | `false` | Accepts `local` in production. Not recommended |
| `SUPABASE_URL`, `SUPABASE_ANON_KEY` | empty | Your project's address and publishable key |
| `SUPABASE_JWT_SECRET` (secret) | none | Only for older Supabase projects that still sign with a shared secret |
| `SUPABASE_SERVICE_KEY` (secret) | none | Server only, for the private recording bucket |
| `MFA_REQUIRED_ROLES` | `admin,manager` | Who must use two-step sign-in |

**First workspace** (used by `python -m app.provision init`)

| Setting | Default | What it does |
| --- | --- | --- |
| `DEFAULT_WORKSPACE` | `demo` | Its short name; also what the public page shows |
| `DEFAULT_MARKET` | `AE` | `AE`, `US`, `GB`, `AU` or `IN` |
| `DEMO_MODE` | `true` | Creates it as a demo workspace with fictional data |
| `COMPANY_NAME`, `AGENT_NAME` | Estara Realty, Tara | Its names; change them later in the dashboard |
| `SEED_ADMIN_EMAIL`, `SEED_ADMIN_PASSWORD` (secret) | owner@estara-demo.com, none | Its administrator, for `AUTH_MODE=local` |
| `DEMO_PASSWORD` | published | Password of the fictional demo staff |
| `DATASET_DIR` | the `dataset` folder | Where the demo data is |

**Calls and limits**

| Setting | Default | What it does |
| --- | --- | --- |
| `HANDOVER_OFFER_SECONDS` | `660` | When the agent starts offering a person (11 minutes) |
| `MAX_CALL_SECONDS` | `900` | When it wraps up politely (15 minutes). Dograh's own stop is set one minute later |
| `TOOL_TIMEOUT_SECONDS` | `4.5` | A slower lookup is given up and answered safely |
| `TOOL_CALLS_PER_MINUTE` | `60` | Per call; stops a looping model |
| `VOICE_CALLS_PER_DAY`, `VOICE_CALLS_PER_IP_HOUR` | `200`, `6` | Limits for browser calls on the public page. Phone calls are not limited |

**Retention.** These are the most the plan allows; a company can choose a shorter recording time.

| Setting | Default | What it does |
| --- | --- | --- |
| `RECORDING_RETENTION_DAYS` | `90` | Cannot be set higher |
| `TRANSCRIPT_RETENTION_DAYS` | `365` | |
| `AUDIT_RETENTION_DAYS` | `730` | Cannot be set lower |

**Storage and other**

| Setting | Default | What it does |
| --- | --- | --- |
| `STORAGE_BACKEND` | `local` | `local` folder or `supabase` private bucket, for recordings |
| `STORAGE_DIR`, `STORAGE_BUCKET` | `./storage`, `estara-recordings` | Where. The API and worker must see the same place |
| `WORKER_INTERVAL_SECONDS` | `30` | Pause between worker rounds |
| `UPLOAD_MAX_MB` | `10` | Largest import or document |
| `PROXIMITY_DEFAULT_KM` | `5` | What "near" means when a buyer gives no distance |
| `NOTIFY_WEBHOOK_URL` | empty | A Slack or Teams address told about visit requests and handovers, without phone numbers |

**Dashboard** (`frontend/.env.local`, read when it is built)

| Setting | Default | What it does |
| --- | --- | --- |
| `NEXT_PUBLIC_API_URL` | `http://localhost:8080` | Where the browser finds the API. Public: never put a secret here |

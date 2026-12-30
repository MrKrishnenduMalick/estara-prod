# Local installation

ESTARA uses ports 3080 (dashboard), 8080 (API) and 5433 (database), so it runs beside Dograh, which
uses 3010, 8000, 5432, 6379 and 9000.

## With Docker (recommended)

You need Docker Desktop (or Docker Engine with Compose) and Python 3.

```bash
python scripts/start.py
```

The launcher creates the local settings on first run, starts the database, API, worker and dashboard,
and waits for the API health check. It never overwrites existing settings or resets the database.
Keep the one-time owner password printed on first run in a password manager. Dograh remains a
separate service and is connected later from **Integrations**.

Open <http://localhost:3080/login> and use the address and password that `setup.py` printed (also in
`backend/.env`, `SEED_ADMIN_PASSWORD`). As an administrator you are asked to set up two-step sign-in
with an authenticator app. The demo manager and agent sign-ins on that page skip this, because they
only see fictional data.

| To | Run |
| --- | --- |
| stop | `docker compose down` |
| stop and delete all data | `docker compose down -v` |
| update after changing the code | `docker compose up -d --build` |
| check the configuration | `docker compose exec api python -m app.provision check` |

## Without Docker

You need Python 3.12 or 3.13, Node 20 or later, and PostgreSQL 16 or later with `pgvector`.

**1. Database.** As a database administrator:

```sql
CREATE ROLE estara_owner LOGIN CREATEROLE PASSWORD 'choose-one';
CREATE DATABASE estara OWNER estara_owner;
\c estara
CREATE EXTENSION IF NOT EXISTS vector;
CREATE EXTENSION IF NOT EXISTS pg_trgm;
CREATE EXTENSION IF NOT EXISTS postgis;   -- optional: exact distances
```

**2. Settings.** Run `python3 scripts/setup.py`, then edit `backend/.env`: put your port and the
owner password in `MIGRATION_DATABASE_URL`, and your port in `DATABASE_URL`.

**3. API.**

```bash
cd backend
python3 -m venv .venv && . .venv/bin/activate        # Windows: .venv\Scripts\activate
pip install -e ".[dev]"
./start.sh        # Windows: python -m app.provision init, then python -m uvicorn app.main:app --port 8080
```

**4. Worker**, in a second terminal: `cd backend && . .venv/bin/activate && python -m app.worker`.
Without it, follow-up messages are not sent, failed call reports are not retried and old data is not
deleted.

**5. Dashboard**, in a third:

```bash
cd frontend
npm ci
npm run dev                      # or: npm run build && npm run serve
```

## Next

Open **Setup** in the dashboard. To take calls you need Dograh ([DOGRAH_SETUP.md](DOGRAH_SETUP.md))
and, for a real phone number, a public address ([TUNNEL.md](TUNNEL.md)).

## The demonstration laptop

Before showing it to a prospect: switch off sleep, use a stable connection, start the tunnel and
leave it running (a quick tunnel gets a new address each time), run **Setup > Set up the agent
again** if the address changed, ring the number once yourself, and reset the demo data under
**Advanced > Common answers**. The browser call on `/talk/` is your backup if the phone line fails.

# Moving to a server

The plan: demonstrate from a laptop, and move to a server or the client's own accounts after the first
paid pilot. The code and the data stay the same; only settings change.

> Not rehearsed here on a real server. The Dockerfiles and `docker-compose.yml` were checked for
> correct syntax, but images could not be built in the environment where this was prepared, because it
> had no access to Docker Hub. CI builds them (`.github/workflows/ci.yml`).

## What runs

| Part | Needs |
| --- | --- |
| API | One container or process, 1 GB memory to start |
| Worker | Same image, command `python -m app.worker`. One is enough; a second waits its turn |
| Dashboard | Static files on any web host, or the nginx image |
| Database | Supabase, or PostgreSQL 16+ |
| Dograh | Its own server, sized by its documentation for the number of calls at once |

Keep the API close to Dograh and the database: each lookup happens while a caller waits.

## Steps

1. Prepare Supabase ([SUPABASE_SETUP.md](SUPABASE_SETUP.md)).
2. Copy the project to the server. Create `backend/.env` there with new secrets and:

   ```
   ENVIRONMENT=production
   AUTH_MODE=supabase
   ALLOW_PRIVATE_PROVIDER_URLS=false
   TRUST_PROXY_HEADERS=true
   PUBLIC_BASE_URL=https://api.client-domain.com
   CORS_ORIGINS=https://crm.client-domain.com
   DEMO_MODE=false
   ```

3. Build the dashboard with the API's address:
   `cd frontend && NEXT_PUBLIC_API_URL=https://api.client-domain.com npm run build`, and publish `out/`.
4. Run the API and worker. With Compose, remove the `db` and `web` services and the two database lines
   under `environment` of `api` and `worker`, so `backend/.env` decides.
5. Put Cloudflare in front ([TUNNEL.md](TUNNEL.md)).
6. Run `python -m app.provision check`, sign in, run **Set up the agent**, and complete
   [LIVE_CALL_CHECKLIST.md](LIVE_CALL_CHECKLIST.md).
7. Move the real phone number only after that list passes.

## Moving a demo client's data

Back up and restore as described in [DATABASE_MIGRATIONS.md](DATABASE_MIGRATIONS.md#backups), and
bring the same `SECRETS_ENCRYPTION_KEY`, or enter the credentials again.

## Watching it

- `GET /api/health/live` answers when the process runs; `GET /api/health` also checks the database and
  its role. Point an uptime monitor at the second.
- Logs go to standard output, one JSON object per line in production. Slow and failed requests are
  logged with an id, returned as `X-Request-Id`; their content is not.
- **Integrations** shows each lookup's usual time and failures, and finished calls that could not be
  processed. **API keys > Recent requests** traces every language-model request.

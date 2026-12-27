# Supabase setup

Supabase gives you the database, staff sign-in with two-step codes, and private storage. The client
owns the project; choose a region that suits the client's data rules.

> Built and tested here against PostgreSQL 16 with the same extensions, roles and forced row
> security, and against simulated Supabase sign-in tokens. It has **not** been run against a live
> Supabase project. Do these steps on a new project and finish with the checks at the end.

## 1. Database

In **Connect**, copy the **Session pooler** address (port 5432). It looks like
`postgresql://postgres.<ref>:<password>@<host>:5432/postgres`.

In `backend/.env`:

```
MIGRATION_DATABASE_URL=<that address>
DATABASE_URL=postgresql://estara_app.<ref>:<a new long password>@<host>:5432/postgres
```

`estara_app` does not exist yet. The next command creates it, with the password you just chose, and
gives it no table and no way around row security:

```bash
cd backend
python -m app.provision init      # migrations, roles, first workspace
python -m app.provision check     # must print OK
```

For a client's own installation set `DEMO_MODE=false` first, or create the company with
`create-workspace` (see [CLIENT_ONBOARDING_GUIDE.md](../CLIENT_ONBOARDING_GUIDE.md)).

The migration removes access for Supabase's `anon` and `authenticated` roles, so the tables cannot be
read through Supabase's automatic API. As a second lock, open **Settings > API** and remove `public`
from the exposed schemas.

## 2. Staff sign-in

1. **Authentication > Sign In / Providers**: turn **off** "Allow new users to sign up". ESTARA
   refuses to link staff while sign-up is open without email confirmation.
2. Same page: turn on email and password. **Authentication > Multi-Factor**: turn on TOTP.
3. **Authentication > URL Configuration**: set the site address to your dashboard, and add
   `https://<dashboard>/login/` to the redirect list, so invitations and password links work.
4. In `backend/.env`:

```
AUTH_MODE=supabase
SUPABASE_URL=https://<ref>.supabase.co
SUPABASE_ANON_KEY=<publishable key>
```

`SUPABASE_JWT_SECRET` is needed only if the project still uses the legacy shared signing secret.

For each person: add them in ESTARA under **Team**, then invite the same address in Supabase
(**Authentication > Users > Invite user**). Their Supabase account is tied to their ESTARA seat the
first time they sign in. Administrators and managers must finish two-step sign-in to get in.

## 3. Recordings (only if you will record calls)

1. **Storage > New bucket**: name `estara-recordings`, **Public bucket: off**.
2. In `backend/.env`: `STORAGE_BACKEND=supabase` and `SUPABASE_SERVICE_KEY=<secret key>`.

The secret key stays on the server. Never put it in the dashboard's settings.

## 4. Check

| Check | Expect |
| --- | --- |
| `python -m app.provision check` | `OK` |
| Dashboard > Integrations > Supabase > Test | Healthy. It names an open sign-up or a public bucket if it finds one |
| Sign in as a manager | Asked for a code |
| Supabase > Advisors > Security | No table reported without row security |

## Backups

Turn on Supabase's own backups (point-in-time recovery if the plan has it) and test a restore; the
go-live list asks for it. Making your own copy needs one extra option, see
[DATABASE_MIGRATIONS.md](DATABASE_MIGRATIONS.md#backups).

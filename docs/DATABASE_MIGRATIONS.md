# Migrations and backups

## Applying migrations

```bash
cd backend
python -m app.provision migrate     # only the tables
python -m app.provision init        # tables, roles, first workspace; safe to repeat
```

`start.sh` and the Docker image run `init` on every start. Both use `MIGRATION_DATABASE_URL`, the
database owner. The application itself never does.

## Upgrading from the earlier ESTARA (`updated-estara`)

Migration `0007` moves a single-company database into the new structure.

1. **Back up.** 0007 cannot be undone in place.
2. Set `MIGRATION_DATABASE_URL` to the owner of the existing tables and `DATABASE_URL` to
   `estara_app` with a new password.
3. `python -m app.provision init`, then `python -m app.provision check`.

What happens to existing data:

| Before | After |
| --- | --- |
| All records | Kept, inside one workspace named `demo`. It is marked as a demo workspace; see below |
| Confirmed visits | Back to `requested`: there is no record of who confirmed them, and the database now requires one |
| Visits only offered on a call | Moved to a separate table; they were never visits |
| Leads | Each is linked to a contact; the same phone or email becomes one contact |
| Vapi accounts, tools and keys | Removed |
| Published demo sign-ins | Kept, for the demo workspace |

If the old database holds a real client's data, tell ESTARA so before anyone signs in, otherwise
"Reset the demo" would be available (it deletes only rows marked as demo data):

```sql
UPDATE workspaces SET is_demo = false, company_name = 'Client name' WHERE slug = 'demo';
```

This upgrade was tested on a database filled by the original project: 40 leads, 31 calls and 2,900
units were all present afterwards.

## Writing a new migration

```bash
cd backend && alembic revision --autogenerate -m "what changes"
```

A new table that belongs to a company needs, besides its columns: the `Tenant` mixin in
`app/models.py`; `ENABLE` and `FORCE ROW LEVEL SECURITY`; the `tenant_isolation` and `owner_access`
policies; and grants to `estara_app`. Copy the pattern from `security()` in migration 0007.
`tests/test_security.py` fails if a table with `workspace_id` lacks them, and the API reports it.

## Backups

Row security also applies to the owner, so a plain `pg_dump` stops with "query would be affected by
row-level security policy". Use:

```bash
pg_dump "$OWNER_URL" --format=custom --enable-row-security --file=estara.dump
```

`OWNER_URL` is `MIGRATION_DATABASE_URL` without `+psycopg`. To restore into an empty database that
has the same extensions and an `estara_app` role:

```bash
pg_restore --dbname="$NEW_OWNER_URL" --no-owner --enable-row-security estara.dump
```

This was rehearsed here: counts matched, all policies were present, and `estara_app` still saw
nothing without a workspace.

Back up separately, and keep apart from the database copy:

- `SECRETS_ENCRYPTION_KEY`. Without it, saved credentials in the backup cannot be read.
- Recordings: the `storage` folder or the Supabase bucket.

A backup keeps personal data past its deletion date. Delete backups on a schedule that fits the
retention you promise. Take one every day, and rehearse a restore before go-live and every three
months.

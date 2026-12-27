# Security

## Keeping companies apart

Every table that holds a company's data has `workspace_id`, with row-level security **enabled and
forced**. The application connects as `estara_app`:

- it owns no table and cannot switch row security off;
- it sees rows only of the workspace set for the current transaction; with none set, it sees nothing;
- links between tables include `workspace_id`, so a row cannot point into another company;
- `audit_log`, `visit_status_history` and `unit_history` can be added to, not changed or deleted.

The API checks its own role at start. In production it refuses to run as a superuser, as an owner, or
if any company table lacks forced row security. `python -m app.provision check` does the same by hand.

The owner account can see everything. It is used only for migrations and for creating or suspending
companies, from the command line. There is no web address for either.

A client can instead have a completely separate installation with its own database; the code is the
same.

## Signing in

| | Production | Demo computer |
| --- | --- | --- |
| Method | Supabase Auth, password and authenticator code | Built-in password (Argon2) and authenticator code |
| Two-step | Required for administrators and managers | The same, except shared demo accounts |

ESTARA checks the Supabase token's signature, audience, issuer, expiry and assurance level, then issues
its own session for up to 10 hours. Changing a role, turning an account off, or "Sign out
everywhere" ends existing sessions at once. Sign-in and code attempts are limited. Sessions travel in a
header, not a cookie, so another website cannot use them.

| Role | Can |
| --- | --- |
| Viewer | Look at leads, calls and inventory |
| Sales agent | Also work leads, confirm visits, deals, play recordings |
| Sales manager | Also change inventory, import, approve documents, download and delete recordings, read the audit log |
| Administrator | Everything, including integrations, API keys, company settings and team |

## Confirming a visit

A database trigger refuses `confirmed` unless the signed-in user is an active member of staff in that
company and is the person named in `confirmed_by_user_id`. It writes the history and audit rows. The
voice agent has no user, so it cannot confirm even with a fault in the code.

## Credentials

- Encrypted with AES-256-GCM. The key is derived for each company and purpose from
  `SECRETS_ENCRYPTION_KEY`, so a value copied to another company cannot be opened.
- Never returned by the API; screens show the last four characters. Not written to logs or the audit
  log.
- Removing a language-model key destroys its encrypted value.
- Access tokens for Dograh are stored only as a hash, work for one company and one purpose, and are
  replaced each time the agent is set up.

**Changing the encryption key**

1. Put the current value in `SECRETS_ENCRYPTION_KEYS_OLD` and a new one in `SECRETS_ENCRYPTION_KEY`.
2. Restart, then `python -m app.provision rotate-secrets`.
3. Empty `SECRETS_ENCRYPTION_KEYS_OLD` and restart.

## Requests from outside

| Source | Proof |
| --- | --- |
| Dograh | Bearer token for one company over https. Dograh does not sign its webhooks, so the token is the proof |
| WhatsApp | Meta's signature with the client's app secret |
| Twilio | Twilio's signature with the client's token |

Repeated deliveries are recognised and applied once. File links in a call report are followed only on
the connected Dograh server. On a public server, saved provider addresses must be https and must not
lead to a private network.

## Recordings

Kept in a private folder or bucket. There is no public link: the dashboard fetches the audio through
the API after checking the role, and every play, download and deletion is logged.

## Before production

- [ ] `ENVIRONMENT=production`; the API starts without complaint
- [ ] `AUTH_MODE=supabase`, public sign-up off
- [ ] New random `SESSION_SECRET` and `SECRETS_ENCRYPTION_KEY`, stored in a password manager
- [ ] `ALLOW_PRIVATE_PROVIDER_URLS=false`, `CORS_ORIGINS` only your dashboard
- [ ] Cloudflare in front ([TUNNEL.md](TUNNEL.md)), database not open to the internet
- [ ] Backup and a rehearsed restore
- [ ] `python3 scripts/check_secrets.py` finds nothing before code is shared

## If something goes wrong

1. Turn off the affected account under **Team**, or stop a company with
   `python -m app.provision suspend --slug <name>`.
2. Replace the credential at the provider, then in ESTARA.
3. Read **Audit log** for what was done and by whom.
4. If personal data may have been exposed, tell the client without delay: they are the controller and
   may have a legal deadline.

No independent penetration test has been done. Arrange one before holding real customer data at
scale.

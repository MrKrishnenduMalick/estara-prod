# Changelog

## 2.1.0 (December 2026)

Rebuilt from `updated-estara` to the locked plan v2.1. The CRM, matching, document search, fact rules
and dashboard design were kept and extended.

**Voice**
- Changed: Dograh replaces the Vapi calling path. ESTARA builds the agent in Dograh with one button.
- Added: the eight agreed lookups, look-up of the caller before the first word, call report with
  repeat protection, and a bridge that lets Dograh speak with Rumik.
- Removed: Vapi code, keys, scripts, web widget and documents; the custom browser voice route.

**Several companies**
- Added: workspaces, forced row security on every company table, restricted database role, roles and
  permissions, provisioning commands.

**Language models**
- Added: unlimited keys, order, health, rest periods, shared limits, backup models, tracing,
  encrypted storage.

**Sales intelligence**
- Added: requirements with "said / guessed / conflicting / not known", readiness with reasons, concerns in the
  customer's words, matched and rejected units, moments, promises, suggested actions, journey.
- Added: fact check of every transcript against what the agent looked up.

**Sales work**
- Added: contacts, deals, meetings, permissions, messages with approval and limits, recordings page,
  transcript search, projects with visit hours, setup guide, integrations with tests, audit log.
- Changed: only staff can confirm a visit, enforced by the database.

**Security and privacy**
- Added: Supabase sign-in and two-step codes, private recordings with consent, automatic deletion.
- Changed: demo sign-ins work only in a workspace marked as a demo.

**Fixed in the original project**
- Funnel and speed figures included numbers that were not measured.
- Some whole Hinglish sentences were answered in English.
- Shared demo passwords worked against any installation.

**Upgrading**: read [docs/DATABASE_MIGRATIONS.md](docs/DATABASE_MIGRATIONS.md) first. Confirmed visits
return to "requested".

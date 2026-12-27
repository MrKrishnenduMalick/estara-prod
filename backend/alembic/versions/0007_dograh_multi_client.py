"""Workspaces, forced Row Level Security, the restricted role, Dograh, the LLM gateway,
recordings, call intelligence, consents, deals and follow-up messages.

Existing single-client data is kept: it moves into one workspace (slug "demo"). Visits that
were confirmed before this release have no record of who confirmed them, so they return to
"requested" and staff confirm them again.

Revision ID: 0007_multi_client
Revises: 0006
"""

from __future__ import annotations

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision = "0007_multi_client"
down_revision = "0006"
branch_labels = None
depends_on = None

APP_ROLE = "estara_app"
WS = "(NULLIF(current_setting('app.workspace_id'::text, true), ''::text))::uuid"

# Tables that exist before this migration and belong to a client.
EXISTING = [
    "team_members", "developers", "projects", "properties", "nearby_places", "property_media",
    "import_batches", "import_rows", "leads", "buyer_preferences", "lead_events",
    "lead_properties", "follow_ups", "calls", "call_summaries", "tool_calls", "visit_slots",
    "site_visits", "settings", "audit_log", "buyer_requirements", "knowledge_documents",
    "knowledge_chunks", "knowledge_verifications", "transfer_events", "notifications",
    "integration_runs", "scenarios", "scenario_versions", "scenario_runs", "scenario_results",
    "rag_models", "evidence_records", "lead_scores",
]


def upgrade() -> None:
    workspaces_and_renames()
    new_tables_and_columns()
    security()


def workspaces_and_renames() -> None:
    op.create_table(
        "workspaces",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("slug", sa.String(48), nullable=False),
        sa.Column("company_name", sa.String(160), nullable=False),
        sa.Column("agent_name", sa.String(60), nullable=False),
        sa.Column("market", sa.String(2), nullable=False),
        sa.Column("timezone", sa.String(48), nullable=False),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("is_demo", sa.Boolean(), nullable=False),
        sa.Column("activated_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("settings", postgresql.JSONB(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_workspaces")),
        sa.UniqueConstraint("slug", name=op.f("uq_workspaces_slug")),
    )
    op.execute(
        """
        INSERT INTO workspaces (id, slug, company_name, agent_name, market, timezone, status,
                                is_demo, settings, created_at, updated_at)
        SELECT gen_random_uuid(), 'demo', 'Estara Realty', 'Tara', 'AE', 'Asia/Dubai', 'active',
               true, '{}'::jsonb, now(), now()
        WHERE EXISTS (SELECT 1 FROM team_members) OR EXISTS (SELECT 1 FROM leads)
           OR EXISTS (SELECT 1 FROM properties)
        """
    )
    op.drop_table("vapi_tools")
    op.drop_table("integration_configs")
    for t in ("calls", "tool_calls", "evidence_records"):
        op.execute(f"ALTER TABLE {t} RENAME COLUMN vapi_call_id TO external_call_id")
    op.execute("ALTER INDEX IF EXISTS ix_tool_calls_vapi_call_id "
               "RENAME TO ix_tool_calls_external_call_id")
    op.execute("ALTER INDEX IF EXISTS ix_evidence_records_vapi_call_id "
               "RENAME TO ix_evidence_records_external_call_id")
    op.execute("ALTER TABLE calls DROP COLUMN IF EXISTS vapi_account")
    op.execute(f"SELECT set_config('app.workspace_id', "
               f"coalesce((SELECT id::text FROM workspaces LIMIT 1), ''), true)")
    for t in EXISTING:
        op.execute(f"ALTER TABLE {t} ADD COLUMN workspace_id uuid")
        op.execute(f"UPDATE {t} SET workspace_id = {WS}")  # noqa: S608
        op.execute(
            f"ALTER TABLE {t} ALTER COLUMN workspace_id SET DEFAULT {WS}, "
            f"ALTER COLUMN workspace_id SET NOT NULL, "
            f"ADD CONSTRAINT fk_{t}_workspace_id_workspaces FOREIGN KEY (workspace_id) "
            f"REFERENCES workspaces (id) ON DELETE CASCADE"
        )
        op.execute(f"CREATE INDEX ix_{t}_workspace_id ON {t} (workspace_id)")
    # Uniqueness is now per workspace.
    for t, old in (
        ("team_members", "email"), ("developers", "name"), ("properties", "property_code"),
        ("nearby_places", "place_code"), ("scenarios", "code"),
    ):
        op.execute(f"ALTER TABLE {t} DROP CONSTRAINT IF EXISTS uq_{t}_{old}")
        op.execute(f"ALTER TABLE {t} ADD CONSTRAINT uq_{t}_workspace_id "
                   f"UNIQUE (workspace_id, {old})")
    op.execute("ALTER TABLE calls DROP CONSTRAINT IF EXISTS uq_calls_vapi_call_id")
    op.execute("ALTER TABLE calls ADD COLUMN provider varchar(24) NOT NULL DEFAULT 'dograh'")
    op.execute("UPDATE calls SET provider = 'simulated' WHERE channel = 'simulated'")
    op.execute("ALTER TABLE calls ALTER COLUMN provider DROP DEFAULT")
    op.execute("ALTER TABLE calls ADD CONSTRAINT uq_calls_workspace_id "
               "UNIQUE (workspace_id, provider, external_call_id)")
    op.execute("ALTER TABLE tool_calls DROP CONSTRAINT IF EXISTS uq_tool_calls_vapi_call_id")
    op.execute("ALTER TABLE tool_calls ADD CONSTRAINT uq_tool_calls_workspace_id "
               "UNIQUE (workspace_id, external_call_id, tool_call_id)")
    op.execute("ALTER TABLE settings DROP CONSTRAINT pk_settings")
    op.execute("ALTER TABLE settings ADD CONSTRAINT pk_settings PRIMARY KEY (workspace_id, key)")
    for t, cols in (
        ("calls", {"direction": "varchar(12) NOT NULL DEFAULT 'inbound'",
                   "recording_consent": "varchar(16) NOT NULL DEFAULT 'not_requested'",
                   "transcript_status": "varchar(16) NOT NULL DEFAULT 'none'"}),
    ):
        for c, d in cols.items():
            op.execute(f"ALTER TABLE {t} ADD COLUMN {c} {d}")
            op.execute(f"ALTER TABLE {t} ALTER COLUMN {c} DROP DEFAULT")
    op.execute("UPDATE calls SET transcript_status = 'available' WHERE transcript IS NOT NULL")
    op.execute("UPDATE leads SET source = 'inbound_call' WHERE source = 'phone_call'")


def new_tables_and_columns() -> None:
    op.create_table('api_tokens',
    sa.Column('id', sa.UUID(), nullable=False),
    sa.Column('kind', sa.String(length=16), nullable=False),
    sa.Column('token_hash', sa.String(length=64), nullable=False),
    sa.Column('last4', sa.String(length=4), nullable=False),
    sa.Column('created_by', sa.String(length=120), nullable=True),
    sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('last_used_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('revoked_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('workspace_id', sa.UUID(), server_default=sa.text("(NULLIF(current_setting('app.workspace_id'::text, true), ''::text))::uuid"), nullable=False),
    sa.ForeignKeyConstraint(['workspace_id'], ['workspaces.id'], name=op.f('fk_api_tokens_workspace_id_workspaces'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_api_tokens')),
    sa.UniqueConstraint('token_hash', name=op.f('uq_api_tokens_token_hash'))
    )
    op.create_index(op.f('ix_api_tokens_workspace_id'), 'api_tokens', ['workspace_id'], unique=False)
    op.create_table('contacts',
    sa.Column('id', sa.UUID(), server_default=sa.text('gen_random_uuid()'), nullable=False),
    sa.Column('full_name', sa.String(length=120), nullable=True),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('workspace_id', sa.UUID(), server_default=sa.text("(NULLIF(current_setting('app.workspace_id'::text, true), ''::text))::uuid"), nullable=False),
    sa.ForeignKeyConstraint(['workspace_id'], ['workspaces.id'], name=op.f('fk_contacts_workspace_id_workspaces'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_contacts'))
    )
    op.create_index(op.f('ix_contacts_workspace_id'), 'contacts', ['workspace_id'], unique=False)
    op.create_table('integrations',
    sa.Column('id', sa.UUID(), nullable=False),
    sa.Column('provider', sa.String(length=32), nullable=False),
    sa.Column('enabled', sa.Boolean(), nullable=False),
    sa.Column('config', postgresql.JSONB(astext_type=sa.Text()), nullable=False),
    sa.Column('secrets', postgresql.JSONB(astext_type=sa.Text()), nullable=False),
    sa.Column('hints', postgresql.JSONB(astext_type=sa.Text()), nullable=False),
    sa.Column('state', sa.String(length=32), nullable=False),
    sa.Column('detail', sa.Text(), nullable=True),
    sa.Column('latency_ms', sa.Integer(), nullable=True),
    sa.Column('info', postgresql.JSONB(astext_type=sa.Text()), nullable=False),
    sa.Column('last_checked_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('last_ok_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('rotated_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('updated_by', sa.String(length=120), nullable=True),
    sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('workspace_id', sa.UUID(), server_default=sa.text("(NULLIF(current_setting('app.workspace_id'::text, true), ''::text))::uuid"), nullable=False),
    sa.ForeignKeyConstraint(['workspace_id'], ['workspaces.id'], name=op.f('fk_integrations_workspace_id_workspaces'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_integrations')),
    sa.UniqueConstraint('workspace_id', 'provider', name=op.f('uq_integrations_workspace_id'))
    )
    op.create_index(op.f('ix_integrations_workspace_id'), 'integrations', ['workspace_id'], unique=False)
    op.create_table('lead_sources',
    sa.Column('id', sa.UUID(), nullable=False),
    sa.Column('key', sa.String(length=24), nullable=False),
    sa.Column('label', sa.String(length=80), nullable=False),
    sa.Column('active', sa.Boolean(), nullable=False),
    sa.Column('workspace_id', sa.UUID(), server_default=sa.text("(NULLIF(current_setting('app.workspace_id'::text, true), ''::text))::uuid"), nullable=False),
    sa.ForeignKeyConstraint(['workspace_id'], ['workspaces.id'], name=op.f('fk_lead_sources_workspace_id_workspaces'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_lead_sources')),
    sa.UniqueConstraint('workspace_id', 'key', name=op.f('uq_lead_sources_workspace_id'))
    )
    op.create_index(op.f('ix_lead_sources_workspace_id'), 'lead_sources', ['workspace_id'], unique=False)
    op.create_table('llm_keys',
    sa.Column('id', sa.UUID(), nullable=False),
    sa.Column('provider', sa.String(length=32), nullable=False),
    sa.Column('name', sa.String(length=80), nullable=False),
    sa.Column('secret_enc', sa.Text(), nullable=False),
    sa.Column('last4', sa.String(length=4), nullable=False),
    sa.Column('fingerprint', sa.String(length=64), nullable=False),
    sa.Column('base_url', sa.String(length=300), nullable=True),
    sa.Column('model', sa.String(length=120), nullable=True),
    sa.Column('quota_group', sa.String(length=60), nullable=True),
    sa.Column('enabled', sa.Boolean(), nullable=False),
    sa.Column('priority', sa.Integer(), nullable=False),
    sa.Column('health', sa.String(length=32), nullable=False),
    sa.Column('failures', sa.Integer(), nullable=False),
    sa.Column('cooldown_until', sa.DateTime(timezone=True), nullable=True),
    sa.Column('last_success_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('last_failure_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('last_error_class', sa.String(length=32), nullable=True),
    sa.Column('last_error', sa.String(length=400), nullable=True),
    sa.Column('limits', postgresql.JSONB(astext_type=sa.Text()), nullable=False),
    sa.Column('success_count', sa.Integer(), nullable=False),
    sa.Column('failure_count', sa.Integer(), nullable=False),
    sa.Column('rotated_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('revoked_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('created_by', sa.String(length=120), nullable=True),
    sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('workspace_id', sa.UUID(), server_default=sa.text("(NULLIF(current_setting('app.workspace_id'::text, true), ''::text))::uuid"), nullable=False),
    sa.ForeignKeyConstraint(['workspace_id'], ['workspaces.id'], name=op.f('fk_llm_keys_workspace_id_workspaces'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_llm_keys'))
    )
    op.create_index('ix_llm_keys_pick', 'llm_keys', ['provider', 'enabled', 'priority'], unique=False)
    op.create_index(op.f('ix_llm_keys_workspace_id'), 'llm_keys', ['workspace_id'], unique=False)
    op.create_table('pipelines',
    sa.Column('id', sa.UUID(), nullable=False),
    sa.Column('name', sa.String(length=80), nullable=False),
    sa.Column('is_default', sa.Boolean(), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('workspace_id', sa.UUID(), server_default=sa.text("(NULLIF(current_setting('app.workspace_id'::text, true), ''::text))::uuid"), nullable=False),
    sa.ForeignKeyConstraint(['workspace_id'], ['workspaces.id'], name=op.f('fk_pipelines_workspace_id_workspaces'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_pipelines')),
    sa.UniqueConstraint('workspace_id', 'name', name=op.f('uq_pipelines_workspace_id'))
    )
    op.create_index(op.f('ix_pipelines_workspace_id'), 'pipelines', ['workspace_id'], unique=False)
    op.create_table('webhook_inbox',
    sa.Column('id', sa.UUID(), nullable=False),
    sa.Column('provider', sa.String(length=24), nullable=False),
    sa.Column('event_key', sa.String(length=200), nullable=False),
    sa.Column('status', sa.String(length=12), nullable=False),
    sa.Column('payload', postgresql.JSONB(astext_type=sa.Text()), nullable=False),
    sa.Column('attempts', sa.Integer(), nullable=False),
    sa.Column('deliveries', sa.Integer(), nullable=False),
    sa.Column('error', sa.String(length=400), nullable=True),
    sa.Column('next_try_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('received_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('processed_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('workspace_id', sa.UUID(), server_default=sa.text("(NULLIF(current_setting('app.workspace_id'::text, true), ''::text))::uuid"), nullable=False),
    sa.ForeignKeyConstraint(['workspace_id'], ['workspaces.id'], name=op.f('fk_webhook_inbox_workspace_id_workspaces'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_webhook_inbox')),
    sa.UniqueConstraint('workspace_id', 'provider', 'event_key', name=op.f('uq_webhook_inbox_workspace_id'))
    )
    op.create_index(op.f('ix_webhook_inbox_workspace_id'), 'webhook_inbox', ['workspace_id'], unique=False)
    op.create_table('contact_points',
    sa.Column('id', sa.UUID(), server_default=sa.text('gen_random_uuid()'), nullable=False),
    sa.Column('contact_id', sa.UUID(), nullable=False),
    sa.Column('kind', sa.String(length=12), nullable=False),
    sa.Column('value', sa.String(length=254), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('workspace_id', sa.UUID(), server_default=sa.text("(NULLIF(current_setting('app.workspace_id'::text, true), ''::text))::uuid"), nullable=False),
    sa.ForeignKeyConstraint(['contact_id'], ['contacts.id'], name=op.f('fk_contact_points_contact_id_contacts'), ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['workspace_id'], ['workspaces.id'], name=op.f('fk_contact_points_workspace_id_workspaces'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_contact_points')),
    sa.UniqueConstraint('workspace_id', 'kind', 'value', name=op.f('uq_contact_points_workspace_id'))
    )
    op.create_index(op.f('ix_contact_points_contact_id'), 'contact_points', ['contact_id'], unique=False)
    op.create_index(op.f('ix_contact_points_workspace_id'), 'contact_points', ['workspace_id'], unique=False)
    op.create_table('llm_requests',
    sa.Column('id', sa.UUID(), nullable=False),
    sa.Column('task', sa.String(length=40), nullable=False),
    sa.Column('idempotency_key', sa.String(length=80), nullable=True),
    sa.Column('status', sa.String(length=12), nullable=False),
    sa.Column('provider', sa.String(length=32), nullable=True),
    sa.Column('model', sa.String(length=120), nullable=True),
    sa.Column('key_id', sa.UUID(), nullable=True),
    sa.Column('attempts', postgresql.JSONB(astext_type=sa.Text()), nullable=False),
    sa.Column('input_tokens', sa.Integer(), nullable=True),
    sa.Column('output_tokens', sa.Integer(), nullable=True),
    sa.Column('result', postgresql.JSONB(astext_type=sa.Text()), nullable=True),
    sa.Column('error', sa.String(length=400), nullable=True),
    sa.Column('duration_ms', sa.Integer(), nullable=True),
    sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('workspace_id', sa.UUID(), server_default=sa.text("(NULLIF(current_setting('app.workspace_id'::text, true), ''::text))::uuid"), nullable=False),
    sa.ForeignKeyConstraint(['key_id'], ['llm_keys.id'], name=op.f('fk_llm_requests_key_id_llm_keys'), ondelete='SET NULL'),
    sa.ForeignKeyConstraint(['workspace_id'], ['workspaces.id'], name=op.f('fk_llm_requests_workspace_id_workspaces'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_llm_requests')),
    sa.UniqueConstraint('workspace_id', 'idempotency_key', name=op.f('uq_llm_requests_workspace_id'))
    )
    op.create_index(op.f('ix_llm_requests_created_at'), 'llm_requests', ['created_at'], unique=False)
    op.create_index(op.f('ix_llm_requests_key_id'), 'llm_requests', ['key_id'], unique=False)
    op.create_index(op.f('ix_llm_requests_task'), 'llm_requests', ['task'], unique=False)
    op.create_index(op.f('ix_llm_requests_workspace_id'), 'llm_requests', ['workspace_id'], unique=False)
    op.create_table('message_templates',
    sa.Column('id', sa.UUID(), nullable=False),
    sa.Column('channel', sa.String(length=12), nullable=False),
    sa.Column('name', sa.String(length=80), nullable=False),
    sa.Column('language', sa.String(length=12), nullable=False),
    sa.Column('subject', sa.String(length=200), nullable=True),
    sa.Column('body', sa.Text(), nullable=False),
    sa.Column('variables', postgresql.JSONB(astext_type=sa.Text()), nullable=False),
    sa.Column('approved', sa.Boolean(), nullable=False),
    sa.Column('approved_by', sa.UUID(), nullable=True),
    sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('workspace_id', sa.UUID(), server_default=sa.text("(NULLIF(current_setting('app.workspace_id'::text, true), ''::text))::uuid"), nullable=False),
    sa.ForeignKeyConstraint(['approved_by'], ['team_members.id'], name=op.f('fk_message_templates_approved_by_team_members'), ondelete='SET NULL'),
    sa.ForeignKeyConstraint(['workspace_id'], ['workspaces.id'], name=op.f('fk_message_templates_workspace_id_workspaces'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_message_templates')),
    sa.UniqueConstraint('workspace_id', 'channel', 'name', 'language', name=op.f('uq_message_templates_workspace_id'))
    )
    op.create_index(op.f('ix_message_templates_approved_by'), 'message_templates', ['approved_by'], unique=False)
    op.create_index(op.f('ix_message_templates_workspace_id'), 'message_templates', ['workspace_id'], unique=False)
    op.create_table('pipeline_stages',
    sa.Column('id', sa.UUID(), nullable=False),
    sa.Column('pipeline_id', sa.UUID(), nullable=False),
    sa.Column('key', sa.String(length=32), nullable=False),
    sa.Column('label', sa.String(length=80), nullable=False),
    sa.Column('position', sa.Integer(), nullable=False),
    sa.Column('outcome', sa.String(length=8), nullable=False),
    sa.Column('workspace_id', sa.UUID(), server_default=sa.text("(NULLIF(current_setting('app.workspace_id'::text, true), ''::text))::uuid"), nullable=False),
    sa.ForeignKeyConstraint(['pipeline_id'], ['pipelines.id'], name=op.f('fk_pipeline_stages_pipeline_id_pipelines'), ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['workspace_id'], ['workspaces.id'], name=op.f('fk_pipeline_stages_workspace_id_workspaces'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_pipeline_stages')),
    sa.UniqueConstraint('pipeline_id', 'key', name=op.f('uq_pipeline_stages_pipeline_id'))
    )
    op.create_index(op.f('ix_pipeline_stages_pipeline_id'), 'pipeline_stages', ['pipeline_id'], unique=False)
    op.create_index(op.f('ix_pipeline_stages_workspace_id'), 'pipeline_stages', ['workspace_id'], unique=False)
    op.create_table('meetings',
    sa.Column('id', sa.UUID(), nullable=False),
    sa.Column('lead_id', sa.UUID(), nullable=False),
    sa.Column('kind', sa.String(length=12), nullable=False),
    sa.Column('starts_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('location', sa.String(length=300), nullable=True),
    sa.Column('status', sa.String(length=12), nullable=False),
    sa.Column('notes', sa.Text(), nullable=True),
    sa.Column('owner_id', sa.UUID(), nullable=True),
    sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('workspace_id', sa.UUID(), server_default=sa.text("(NULLIF(current_setting('app.workspace_id'::text, true), ''::text))::uuid"), nullable=False),
    sa.ForeignKeyConstraint(['lead_id'], ['leads.id'], name=op.f('fk_meetings_lead_id_leads'), ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['owner_id'], ['team_members.id'], name=op.f('fk_meetings_owner_id_team_members'), ondelete='SET NULL'),
    sa.ForeignKeyConstraint(['workspace_id'], ['workspaces.id'], name=op.f('fk_meetings_workspace_id_workspaces'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_meetings'))
    )
    op.create_index(op.f('ix_meetings_lead_id'), 'meetings', ['lead_id'], unique=False)
    op.create_index(op.f('ix_meetings_owner_id'), 'meetings', ['owner_id'], unique=False)
    op.create_index(op.f('ix_meetings_starts_at'), 'meetings', ['starts_at'], unique=False)
    op.create_index(op.f('ix_meetings_workspace_id'), 'meetings', ['workspace_id'], unique=False)
    op.create_table('call_intelligence',
    sa.Column('call_id', sa.UUID(), nullable=False),
    sa.Column('lead_id', sa.UUID(), nullable=True),
    sa.Column('version', sa.String(length=24), nullable=False),
    sa.Column('data', postgresql.JSONB(astext_type=sa.Text()), nullable=False),
    sa.Column('unsupported_claims', sa.Integer(), nullable=False),
    sa.Column('llm_status', sa.String(length=24), nullable=False),
    sa.Column('llm_request_id', sa.UUID(), nullable=True),
    sa.Column('built_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('workspace_id', sa.UUID(), server_default=sa.text("(NULLIF(current_setting('app.workspace_id'::text, true), ''::text))::uuid"), nullable=False),
    sa.ForeignKeyConstraint(['call_id'], ['calls.id'], name=op.f('fk_call_intelligence_call_id_calls'), ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['lead_id'], ['leads.id'], name=op.f('fk_call_intelligence_lead_id_leads'), ondelete='SET NULL'),
    sa.ForeignKeyConstraint(['llm_request_id'], ['llm_requests.id'], name=op.f('fk_call_intelligence_llm_request_id_llm_requests'), ondelete='SET NULL'),
    sa.ForeignKeyConstraint(['workspace_id'], ['workspaces.id'], name=op.f('fk_call_intelligence_workspace_id_workspaces'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('call_id', name=op.f('pk_call_intelligence'))
    )
    op.create_index(op.f('ix_call_intelligence_lead_id'), 'call_intelligence', ['lead_id'], unique=False)
    op.create_index(op.f('ix_call_intelligence_llm_request_id'), 'call_intelligence', ['llm_request_id'], unique=False)
    op.create_index(op.f('ix_call_intelligence_workspace_id'), 'call_intelligence', ['workspace_id'], unique=False)
    op.create_table('concerns',
    sa.Column('id', sa.UUID(), nullable=False),
    sa.Column('lead_id', sa.UUID(), nullable=False),
    sa.Column('call_id', sa.UUID(), nullable=True),
    sa.Column('text', sa.Text(), nullable=False),
    sa.Column('exact_words', sa.Text(), nullable=True),
    sa.Column('context', sa.Text(), nullable=True),
    sa.Column('category', sa.String(length=32), nullable=False),
    sa.Column('status', sa.String(length=12), nullable=False),
    sa.Column('evidence', postgresql.JSONB(astext_type=sa.Text()), nullable=False),
    sa.Column('needs_human', sa.Boolean(), nullable=False),
    sa.Column('recommended_response', sa.Text(), nullable=True),
    sa.Column('source', sa.String(length=16), nullable=False),
    sa.Column('resolved_by', sa.UUID(), nullable=True),
    sa.Column('resolved_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('workspace_id', sa.UUID(), server_default=sa.text("(NULLIF(current_setting('app.workspace_id'::text, true), ''::text))::uuid"), nullable=False),
    sa.ForeignKeyConstraint(['call_id'], ['calls.id'], name=op.f('fk_concerns_call_id_calls'), ondelete='SET NULL'),
    sa.ForeignKeyConstraint(['lead_id'], ['leads.id'], name=op.f('fk_concerns_lead_id_leads'), ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['resolved_by'], ['team_members.id'], name=op.f('fk_concerns_resolved_by_team_members'), ondelete='SET NULL'),
    sa.ForeignKeyConstraint(['workspace_id'], ['workspaces.id'], name=op.f('fk_concerns_workspace_id_workspaces'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_concerns'))
    )
    op.create_index(op.f('ix_concerns_call_id'), 'concerns', ['call_id'], unique=False)
    op.create_index(op.f('ix_concerns_lead_id'), 'concerns', ['lead_id'], unique=False)
    op.create_index(op.f('ix_concerns_resolved_by'), 'concerns', ['resolved_by'], unique=False)
    op.create_index(op.f('ix_concerns_workspace_id'), 'concerns', ['workspace_id'], unique=False)
    op.create_table('consents',
    sa.Column('id', sa.UUID(), nullable=False),
    sa.Column('contact_id', sa.UUID(), nullable=True),
    sa.Column('lead_id', sa.UUID(), nullable=True),
    sa.Column('call_id', sa.UUID(), nullable=True),
    sa.Column('kind', sa.String(length=24), nullable=False),
    sa.Column('status', sa.String(length=12), nullable=False),
    sa.Column('market', sa.String(length=2), nullable=True),
    sa.Column('method', sa.String(length=24), nullable=False),
    sa.Column('evidence', sa.Text(), nullable=True),
    sa.Column('recorded_by', sa.String(length=120), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('workspace_id', sa.UUID(), server_default=sa.text("(NULLIF(current_setting('app.workspace_id'::text, true), ''::text))::uuid"), nullable=False),
    sa.ForeignKeyConstraint(['call_id'], ['calls.id'], name=op.f('fk_consents_call_id_calls'), ondelete='SET NULL'),
    sa.ForeignKeyConstraint(['contact_id'], ['contacts.id'], name=op.f('fk_consents_contact_id_contacts'), ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['lead_id'], ['leads.id'], name=op.f('fk_consents_lead_id_leads'), ondelete='SET NULL'),
    sa.ForeignKeyConstraint(['workspace_id'], ['workspaces.id'], name=op.f('fk_consents_workspace_id_workspaces'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_consents'))
    )
    op.create_index(op.f('ix_consents_call_id'), 'consents', ['call_id'], unique=False)
    op.create_index(op.f('ix_consents_contact_id'), 'consents', ['contact_id'], unique=False)
    op.create_index(op.f('ix_consents_lead_id'), 'consents', ['lead_id'], unique=False)
    op.create_index('ix_consents_lookup', 'consents', ['contact_id', 'kind', 'created_at'], unique=False)
    op.create_index(op.f('ix_consents_workspace_id'), 'consents', ['workspace_id'], unique=False)
    op.create_table('deals',
    sa.Column('id', sa.UUID(), nullable=False),
    sa.Column('lead_id', sa.UUID(), nullable=False),
    sa.Column('property_id', sa.UUID(), nullable=True),
    sa.Column('pipeline_id', sa.UUID(), nullable=False),
    sa.Column('stage_id', sa.UUID(), nullable=False),
    sa.Column('title', sa.String(length=200), nullable=False),
    sa.Column('amount', sa.Numeric(precision=18, scale=2), nullable=True),
    sa.Column('currency', sa.String(length=3), nullable=True),
    sa.Column('expected_close', sa.Date(), nullable=True),
    sa.Column('owner_id', sa.UUID(), nullable=True),
    sa.Column('lost_reason', sa.String(length=300), nullable=True),
    sa.Column('closed_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('workspace_id', sa.UUID(), server_default=sa.text("(NULLIF(current_setting('app.workspace_id'::text, true), ''::text))::uuid"), nullable=False),
    sa.ForeignKeyConstraint(['lead_id'], ['leads.id'], name=op.f('fk_deals_lead_id_leads'), ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['owner_id'], ['team_members.id'], name=op.f('fk_deals_owner_id_team_members'), ondelete='SET NULL'),
    sa.ForeignKeyConstraint(['pipeline_id'], ['pipelines.id'], name=op.f('fk_deals_pipeline_id_pipelines'), ondelete='RESTRICT'),
    sa.ForeignKeyConstraint(['property_id'], ['properties.id'], name=op.f('fk_deals_property_id_properties'), ondelete='SET NULL'),
    sa.ForeignKeyConstraint(['stage_id'], ['pipeline_stages.id'], name=op.f('fk_deals_stage_id_pipeline_stages'), ondelete='RESTRICT'),
    sa.ForeignKeyConstraint(['workspace_id'], ['workspaces.id'], name=op.f('fk_deals_workspace_id_workspaces'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_deals'))
    )
    op.create_index(op.f('ix_deals_lead_id'), 'deals', ['lead_id'], unique=False)
    op.create_index(op.f('ix_deals_owner_id'), 'deals', ['owner_id'], unique=False)
    op.create_index(op.f('ix_deals_pipeline_id'), 'deals', ['pipeline_id'], unique=False)
    op.create_index(op.f('ix_deals_property_id'), 'deals', ['property_id'], unique=False)
    op.create_index(op.f('ix_deals_stage_id'), 'deals', ['stage_id'], unique=False)
    op.create_index(op.f('ix_deals_workspace_id'), 'deals', ['workspace_id'], unique=False)
    op.create_table('outbound_messages',
    sa.Column('id', sa.UUID(), nullable=False),
    sa.Column('lead_id', sa.UUID(), nullable=False),
    sa.Column('follow_up_id', sa.UUID(), nullable=True),
    sa.Column('template_id', sa.UUID(), nullable=True),
    sa.Column('channel', sa.String(length=12), nullable=False),
    sa.Column('dedupe_key', sa.String(length=120), nullable=False),
    sa.Column('status', sa.String(length=12), nullable=False),
    sa.Column('scheduled_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('attempts', sa.Integer(), nullable=False),
    sa.Column('max_attempts', sa.Integer(), nullable=False),
    sa.Column('provider_message_id', sa.String(length=200), nullable=True),
    sa.Column('error', sa.String(length=400), nullable=True),
    sa.Column('sent_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('replied_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('no_reply_task_id', sa.UUID(), nullable=True),
    sa.Column('created_by', sa.String(length=80), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('workspace_id', sa.UUID(), server_default=sa.text("(NULLIF(current_setting('app.workspace_id'::text, true), ''::text))::uuid"), nullable=False),
    sa.ForeignKeyConstraint(['follow_up_id'], ['follow_ups.id'], name=op.f('fk_outbound_messages_follow_up_id_follow_ups'), ondelete='SET NULL'),
    sa.ForeignKeyConstraint(['lead_id'], ['leads.id'], name=op.f('fk_outbound_messages_lead_id_leads'), ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['template_id'], ['message_templates.id'], name=op.f('fk_outbound_messages_template_id_message_templates'), ondelete='SET NULL'),
    sa.ForeignKeyConstraint(['workspace_id'], ['workspaces.id'], name=op.f('fk_outbound_messages_workspace_id_workspaces'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_outbound_messages')),
    sa.UniqueConstraint('workspace_id', 'dedupe_key', name=op.f('uq_outbound_messages_workspace_id'))
    )
    op.create_index(op.f('ix_outbound_messages_follow_up_id'), 'outbound_messages', ['follow_up_id'], unique=False)
    op.create_index(op.f('ix_outbound_messages_lead_id'), 'outbound_messages', ['lead_id'], unique=False)
    op.create_index(op.f('ix_outbound_messages_provider_message_id'), 'outbound_messages', ['provider_message_id'], unique=False)
    op.create_index(op.f('ix_outbound_messages_scheduled_at'), 'outbound_messages', ['scheduled_at'], unique=False)
    op.create_index(op.f('ix_outbound_messages_status'), 'outbound_messages', ['status'], unique=False)
    op.create_index(op.f('ix_outbound_messages_template_id'), 'outbound_messages', ['template_id'], unique=False)
    op.create_index(op.f('ix_outbound_messages_workspace_id'), 'outbound_messages', ['workspace_id'], unique=False)
    op.create_table('recommended_actions',
    sa.Column('id', sa.UUID(), nullable=False),
    sa.Column('lead_id', sa.UUID(), nullable=False),
    sa.Column('call_id', sa.UUID(), nullable=True),
    sa.Column('dedupe_key', sa.String(length=80), nullable=False),
    sa.Column('kind', sa.String(length=32), nullable=False),
    sa.Column('title', sa.String(length=300), nullable=False),
    sa.Column('reason', sa.Text(), nullable=False),
    sa.Column('evidence', postgresql.JSONB(astext_type=sa.Text()), nullable=False),
    sa.Column('priority', sa.Integer(), nullable=False),
    sa.Column('due_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('status', sa.String(length=12), nullable=False),
    sa.Column('edited_from', sa.String(length=300), nullable=True),
    sa.Column('dismiss_reason', sa.String(length=300), nullable=True),
    sa.Column('task_id', sa.UUID(), nullable=True),
    sa.Column('decided_by', sa.UUID(), nullable=True),
    sa.Column('decided_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('workspace_id', sa.UUID(), server_default=sa.text("(NULLIF(current_setting('app.workspace_id'::text, true), ''::text))::uuid"), nullable=False),
    sa.ForeignKeyConstraint(['call_id'], ['calls.id'], name=op.f('fk_recommended_actions_call_id_calls'), ondelete='SET NULL'),
    sa.ForeignKeyConstraint(['decided_by'], ['team_members.id'], name=op.f('fk_recommended_actions_decided_by_team_members'), ondelete='SET NULL'),
    sa.ForeignKeyConstraint(['lead_id'], ['leads.id'], name=op.f('fk_recommended_actions_lead_id_leads'), ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['task_id'], ['follow_ups.id'], name=op.f('fk_recommended_actions_task_id_follow_ups'), ondelete='SET NULL'),
    sa.ForeignKeyConstraint(['workspace_id'], ['workspaces.id'], name=op.f('fk_recommended_actions_workspace_id_workspaces'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_recommended_actions')),
    sa.UniqueConstraint('workspace_id', 'lead_id', 'dedupe_key', name=op.f('uq_recommended_actions_workspace_id'))
    )
    op.create_index(op.f('ix_recommended_actions_call_id'), 'recommended_actions', ['call_id'], unique=False)
    op.create_index(op.f('ix_recommended_actions_decided_by'), 'recommended_actions', ['decided_by'], unique=False)
    op.create_index(op.f('ix_recommended_actions_lead_id'), 'recommended_actions', ['lead_id'], unique=False)
    op.create_index(op.f('ix_recommended_actions_status'), 'recommended_actions', ['status'], unique=False)
    op.create_index(op.f('ix_recommended_actions_task_id'), 'recommended_actions', ['task_id'], unique=False)
    op.create_index(op.f('ix_recommended_actions_workspace_id'), 'recommended_actions', ['workspace_id'], unique=False)
    op.create_table('transcript_segments',
    sa.Column('id', sa.UUID(), nullable=False),
    sa.Column('call_id', sa.UUID(), nullable=False),
    sa.Column('position', sa.Integer(), nullable=False),
    sa.Column('speaker', sa.String(length=12), nullable=False),
    sa.Column('text', sa.Text(), nullable=False),
    sa.Column('at_seconds', sa.Float(), nullable=True),
    sa.Column('workspace_id', sa.UUID(), server_default=sa.text("(NULLIF(current_setting('app.workspace_id'::text, true), ''::text))::uuid"), nullable=False),
    sa.ForeignKeyConstraint(['call_id'], ['calls.id'], name=op.f('fk_transcript_segments_call_id_calls'), ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['workspace_id'], ['workspaces.id'], name=op.f('fk_transcript_segments_workspace_id_workspaces'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_transcript_segments')),
    sa.UniqueConstraint('call_id', 'position', name=op.f('uq_transcript_segments_call_id'))
    )
    op.create_index(op.f('ix_transcript_segments_call_id'), 'transcript_segments', ['call_id'], unique=False)
    op.create_index(op.f('ix_transcript_segments_workspace_id'), 'transcript_segments', ['workspace_id'], unique=False)
    op.create_table('unit_history',
    sa.Column('id', sa.UUID(), server_default=sa.text('gen_random_uuid()'), nullable=False),
    sa.Column('property_id', sa.UUID(), nullable=False),
    sa.Column('field', sa.String(length=16), nullable=False),
    sa.Column('old_value', sa.String(length=60), nullable=True),
    sa.Column('new_value', sa.String(length=60), nullable=True),
    sa.Column('user_id', sa.UUID(), nullable=True),
    sa.Column('at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('workspace_id', sa.UUID(), server_default=sa.text("(NULLIF(current_setting('app.workspace_id'::text, true), ''::text))::uuid"), nullable=False),
    sa.ForeignKeyConstraint(['property_id'], ['properties.id'], name=op.f('fk_unit_history_property_id_properties'), ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['workspace_id'], ['workspaces.id'], name=op.f('fk_unit_history_workspace_id_workspaces'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_unit_history'))
    )
    op.create_index('ix_unit_history_property_at', 'unit_history', ['property_id', 'at'], unique=False)
    op.create_index(op.f('ix_unit_history_property_id'), 'unit_history', ['property_id'], unique=False)
    op.create_index(op.f('ix_unit_history_workspace_id'), 'unit_history', ['workspace_id'], unique=False)
    op.create_table('visit_offers',
    sa.Column('id', sa.UUID(), nullable=False),
    sa.Column('lead_id', sa.UUID(), nullable=False),
    sa.Column('property_id', sa.UUID(), nullable=True),
    sa.Column('call_id', sa.UUID(), nullable=True),
    sa.Column('response', sa.String(length=12), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('workspace_id', sa.UUID(), server_default=sa.text("(NULLIF(current_setting('app.workspace_id'::text, true), ''::text))::uuid"), nullable=False),
    sa.ForeignKeyConstraint(['call_id'], ['calls.id'], name=op.f('fk_visit_offers_call_id_calls'), ondelete='SET NULL'),
    sa.ForeignKeyConstraint(['lead_id'], ['leads.id'], name=op.f('fk_visit_offers_lead_id_leads'), ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['property_id'], ['properties.id'], name=op.f('fk_visit_offers_property_id_properties'), ondelete='SET NULL'),
    sa.ForeignKeyConstraint(['workspace_id'], ['workspaces.id'], name=op.f('fk_visit_offers_workspace_id_workspaces'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_visit_offers'))
    )
    op.create_index(op.f('ix_visit_offers_call_id'), 'visit_offers', ['call_id'], unique=False)
    op.create_index(op.f('ix_visit_offers_lead_id'), 'visit_offers', ['lead_id'], unique=False)
    op.create_index(op.f('ix_visit_offers_property_id'), 'visit_offers', ['property_id'], unique=False)
    op.create_index(op.f('ix_visit_offers_workspace_id'), 'visit_offers', ['workspace_id'], unique=False)
    op.create_table('call_recordings',
    sa.Column('id', sa.UUID(), nullable=False),
    sa.Column('call_id', sa.UUID(), nullable=False),
    sa.Column('lead_id', sa.UUID(), nullable=True),
    sa.Column('status', sa.String(length=20), nullable=False),
    sa.Column('detail', sa.String(length=300), nullable=True),
    sa.Column('consent_id', sa.UUID(), nullable=True),
    sa.Column('storage_key', sa.String(length=300), nullable=True),
    sa.Column('content_type', sa.String(length=60), nullable=True),
    sa.Column('bytes', sa.Integer(), nullable=True),
    sa.Column('sha256', sa.String(length=64), nullable=True),
    sa.Column('duration_seconds', sa.Integer(), nullable=True),
    sa.Column('started_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('expires_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('deleted_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('workspace_id', sa.UUID(), server_default=sa.text("(NULLIF(current_setting('app.workspace_id'::text, true), ''::text))::uuid"), nullable=False),
    sa.ForeignKeyConstraint(['call_id'], ['calls.id'], name=op.f('fk_call_recordings_call_id_calls'), ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['consent_id'], ['consents.id'], name=op.f('fk_call_recordings_consent_id_consents'), ondelete='SET NULL'),
    sa.ForeignKeyConstraint(['lead_id'], ['leads.id'], name=op.f('fk_call_recordings_lead_id_leads'), ondelete='SET NULL'),
    sa.ForeignKeyConstraint(['workspace_id'], ['workspaces.id'], name=op.f('fk_call_recordings_workspace_id_workspaces'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_call_recordings')),
    sa.UniqueConstraint('call_id', name=op.f('uq_call_recordings_call_id'))
    )
    op.create_index(op.f('ix_call_recordings_call_id'), 'call_recordings', ['call_id'], unique=False)
    op.create_index(op.f('ix_call_recordings_consent_id'), 'call_recordings', ['consent_id'], unique=False)
    op.create_index(op.f('ix_call_recordings_expires_at'), 'call_recordings', ['expires_at'], unique=False)
    op.create_index(op.f('ix_call_recordings_lead_id'), 'call_recordings', ['lead_id'], unique=False)
    op.create_index(op.f('ix_call_recordings_status'), 'call_recordings', ['status'], unique=False)
    op.create_index(op.f('ix_call_recordings_workspace_id'), 'call_recordings', ['workspace_id'], unique=False)
    op.create_table('visit_status_history',
    sa.Column('id', sa.UUID(), server_default=sa.text('gen_random_uuid()'), nullable=False),
    sa.Column('visit_id', sa.UUID(), nullable=False),
    sa.Column('from_status', sa.String(length=24), nullable=True),
    sa.Column('to_status', sa.String(length=24), nullable=False),
    sa.Column('user_id', sa.UUID(), nullable=True),
    sa.Column('at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('workspace_id', sa.UUID(), server_default=sa.text("(NULLIF(current_setting('app.workspace_id'::text, true), ''::text))::uuid"), nullable=False),
    sa.ForeignKeyConstraint(['visit_id'], ['site_visits.id'], name=op.f('fk_visit_status_history_visit_id_site_visits'), ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['workspace_id'], ['workspaces.id'], name=op.f('fk_visit_status_history_workspace_id_workspaces'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_visit_status_history'))
    )
    op.create_index(op.f('ix_visit_status_history_visit_id'), 'visit_status_history', ['visit_id'], unique=False)
    op.create_index(op.f('ix_visit_status_history_workspace_id'), 'visit_status_history', ['workspace_id'], unique=False)
    op.add_column('calls', sa.Column('called_number', sa.String(length=32), nullable=True))
    op.add_column('calls', sa.Column('workflow_id', sa.String(length=64), nullable=True))
    op.add_column('calls', sa.Column('disclosure_given_at', sa.DateTime(timezone=True), nullable=True))
    op.alter_column('evidence_records', 'external_call_id',
               existing_type=sa.VARCHAR(length=80),
               type_=sa.String(length=120),
               existing_nullable=True)
    op.add_column('leads', sa.Column('contact_id', sa.UUID(), nullable=True))
    op.create_index(op.f('ix_leads_contact_id'), 'leads', ['contact_id'], unique=False)
    op.create_foreign_key(op.f('fk_leads_contact_id_contacts'), 'leads', 'contacts', ['contact_id'], ['id'], ondelete='SET NULL')
    op.add_column('projects', sa.Column('code', sa.String(length=40), nullable=True))
    op.add_column('projects', sa.Column('overview', sa.Text(), nullable=True))
    op.add_column('projects', sa.Column('status', sa.String(length=24), server_default='active', nullable=False))
    op.add_column('projects', sa.Column('possession_date', sa.Date(), nullable=True))
    op.add_column('projects', sa.Column('regulatory_id', sa.String(length=80), nullable=True))
    op.add_column('properties', sa.Column('verified_at', sa.DateTime(timezone=True), nullable=True))
    op.add_column('properties', sa.Column('unit_number', sa.String(length=40), nullable=True))
    move_visits()
    op.add_column('site_visits', sa.Column('confirmed_by_user_id', sa.UUID(), nullable=True))
    op.add_column('site_visits', sa.Column('confirmed_at', sa.DateTime(timezone=True), nullable=True))
    op.add_column('site_visits', sa.Column('requested_slot_id', sa.UUID(), nullable=True))
    op.alter_column('site_visits', 'scheduled_at',
               existing_type=postgresql.TIMESTAMP(timezone=True),
               nullable=False)
    op.alter_column('site_visits', 'status',
               existing_type=sa.VARCHAR(length=16),
               type_=sa.String(length=24),
               existing_nullable=False)
    op.create_index(op.f('ix_site_visits_confirmed_by_user_id'), 'site_visits', ['confirmed_by_user_id'], unique=False)
    op.create_index(op.f('ix_site_visits_requested_slot_id'), 'site_visits', ['requested_slot_id'], unique=False)
    op.create_foreign_key(op.f('fk_site_visits_requested_slot_id_visit_slots'), 'site_visits', 'visit_slots', ['requested_slot_id'], ['id'], ondelete='SET NULL')
    op.create_foreign_key(op.f('fk_site_visits_confirmed_by_user_id_team_members'), 'site_visits', 'team_members', ['confirmed_by_user_id'], ['id'], ondelete='RESTRICT')
    op.add_column('team_members', sa.Column('auth_user_id', sa.UUID(), nullable=True))
    op.add_column('team_members', sa.Column('mfa_secret_enc', sa.Text(), nullable=True))
    op.add_column('team_members', sa.Column('mfa_enabled', sa.Boolean(), server_default=sa.text('false'), nullable=False))
    op.add_column('team_members', sa.Column('mfa_last_step', sa.Integer(), nullable=True))
    op.add_column('team_members', sa.Column('session_version', sa.Integer(), server_default='1', nullable=False))
    op.alter_column('team_members', 'password_hash',
               existing_type=sa.VARCHAR(length=255),
               nullable=True)
    op.create_index(op.f('ix_team_members_auth_user_id'), 'team_members', ['auth_user_id'], unique=False)


def move_visits() -> None:
    """Visits only talked about become offers; the six states of the locked plan remain."""
    op.execute("ALTER TABLE site_visits DROP CONSTRAINT IF EXISTS "
               "ck_site_visits_scheduled_when_booked")
    op.execute(
        """
        INSERT INTO visit_offers (id, workspace_id, lead_id, property_id, response, created_at,
                                  updated_at)
        SELECT id, workspace_id, lead_id, property_id,
               CASE status WHEN 'offered' THEN 'offered' WHEN 'accepted' THEN 'accepted'
                           ELSE 'declined' END, created_at, updated_at
        FROM site_visits WHERE scheduled_at IS NULL OR status IN ('offered', 'accepted')
        """
    )
    op.execute("DELETE FROM site_visits WHERE scheduled_at IS NULL "
               "OR status IN ('offered', 'accepted')")
    op.execute("UPDATE site_visits SET status = 'requested' "
               "WHERE status IN ('confirmed', 'rescheduled')")
    op.execute("UPDATE site_visits SET status = 'cancelled' WHERE status = 'failed'")


def _tables(where: str) -> list[str]:
    rows = op.get_bind().execute(
        sa.text(f"SELECT c.relname FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace "
                f"WHERE n.nspname = current_schema() AND c.relkind = 'r' AND {where} "
                f"ORDER BY 1")
    )
    return [r[0] for r in rows]


def security() -> None:
    """Database-side enforcement. Everything here holds even if application code is wrong."""
    owner = op.get_bind().scalar(sa.text("SELECT quote_ident(current_user)"))
    op.execute(
        f"""
        DO $$ BEGIN
          IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = '{APP_ROLE}') THEN
            CREATE ROLE {APP_ROLE} NOLOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOBYPASSRLS;
          END IF;
        END $$;
        """
    )
    op.execute(f"GRANT USAGE ON SCHEMA public TO {APP_ROLE}")
    op.execute(f"REVOKE CREATE ON SCHEMA public FROM {APP_ROLE}")
    tenant = _tables(
        "EXISTS (SELECT 1 FROM pg_attribute a WHERE a.attrelid = c.oid "
        "AND a.attname = 'workspace_id' AND NOT a.attisdropped)"
    )
    history = {"audit_log", "visit_status_history", "unit_history"}  # append only
    for t in tenant:
        op.execute(f"ALTER TABLE {t} ENABLE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE {t} FORCE ROW LEVEL SECURITY")
        op.execute(
            f"CREATE POLICY tenant_isolation ON {t} TO {APP_ROLE} "
            f"USING (workspace_id = {WS}) WITH CHECK (workspace_id = {WS})"
        )
        # The owner runs migrations and provisioning only; the application never connects as it.
        op.execute(f"CREATE POLICY owner_access ON {t} TO {owner} USING (true) WITH CHECK (true)")
        grants = "SELECT, INSERT" if t in history else "SELECT, INSERT, UPDATE, DELETE"
        op.execute(f"GRANT {grants} ON {t} TO {APP_ROLE}")
    for t in ("workspaces", "roles"):
        op.execute(f"ALTER TABLE {t} ENABLE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE {t} FORCE ROW LEVEL SECURITY")
        op.execute(f"CREATE POLICY owner_access ON {t} TO {owner} USING (true) WITH CHECK (true)")
        op.execute(f"GRANT SELECT ON {t} TO {APP_ROLE}")
    op.execute(f"CREATE POLICY own_workspace ON workspaces TO {APP_ROLE} USING (id = {WS}) "
               f"WITH CHECK (id = {WS})")
    op.execute(f"GRANT UPDATE (company_name, agent_name, market, timezone, settings, "
               f"activated_at, updated_at) ON workspaces TO {APP_ROLE}")
    op.execute(f"CREATE POLICY role_catalog ON roles FOR SELECT TO {APP_ROLE} USING (true)")
    op.execute(f"GRANT SELECT ON alembic_version TO {APP_ROLE}")
    op.execute(
        f"""
        DO $$ BEGIN
          IF (SELECT relrowsecurity FROM pg_class WHERE oid = 'alembic_version'::regclass) THEN
            CREATE POLICY read_version ON alembic_version FOR SELECT TO {APP_ROLE} USING (true);
          END IF;
        END $$;
        """
    )
    # pg_trgm finds a project or locality whose name was misheard or misspelled.
    op.execute(
        """
        DO $$ BEGIN
          IF EXISTS (SELECT 1 FROM pg_available_extensions WHERE name = 'pg_trgm') THEN
            CREATE EXTENSION IF NOT EXISTS pg_trgm;
            CREATE INDEX IF NOT EXISTS ix_properties_name_trgm ON properties
              USING gin (name gin_trgm_ops);
            CREATE INDEX IF NOT EXISTS ix_properties_locality_trgm ON properties
              USING gin (locality gin_trgm_ops);
            CREATE INDEX IF NOT EXISTS ix_projects_name_trgm ON projects
              USING gin (name gin_trgm_ops);
          END IF;
        EXCEPTION WHEN OTHERS THEN
          RAISE NOTICE 'pg_trgm not enabled: %', SQLERRM;
        END $$;
        """
    )
    # Supabase's own API roles never read these tables; the browser talks only to ESTARA.
    op.execute(
        """
        DO $$ DECLARE r text; BEGIN
          FOREACH r IN ARRAY ARRAY['anon', 'authenticated'] LOOP
            IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = r) THEN
              EXECUTE format('REVOKE ALL ON ALL TABLES IN SCHEMA public FROM %I', r);
              EXECUTE format('ALTER DEFAULT PRIVILEGES IN SCHEMA public '
                             'REVOKE ALL ON TABLES FROM %I', r);
            END IF;
          END LOOP;
        END $$;
        """
    )
    same_workspace_links(tenant)
    lookups()
    visit_rules()
    record_keeping()


def same_workspace_links(tenant: list[str]) -> None:
    """Foreign keys are checked without row policies, so a row could point at another client's
    id if one leaked. A second, composite key makes every link stay inside the workspace."""
    links = op.get_bind().execute(
        sa.text(
            """
            SELECT con.conrelid::regclass::text, a.attname, con.confrelid::regclass::text
            FROM pg_constraint con
            JOIN pg_attribute a ON a.attrelid = con.conrelid AND a.attnum = con.conkey[1]
            JOIN pg_attribute f ON f.attrelid = con.confrelid AND f.attnum = con.confkey[1]
            WHERE con.contype = 'f' AND cardinality(con.conkey) = 1 AND f.attname = 'id'
            ORDER BY 1, 2
            """
        )
    ).all()
    links = [x for x in links if x[0] in tenant and x[2] in tenant]
    for parent in sorted({p for _, _, p in links}):
        op.execute(f"CREATE UNIQUE INDEX wskey_{parent} ON {parent} (workspace_id, id)")
        op.execute(f"ALTER TABLE {parent} ADD CONSTRAINT wskey_{parent} UNIQUE USING INDEX "
                   f"wskey_{parent}")
    for child, col, parent in links:
        name = f"wsfk_{child}_{col}"[:63]
        op.execute(f"ALTER TABLE {child} ADD CONSTRAINT {name} FOREIGN KEY (workspace_id, {col}) "
                   f"REFERENCES {parent} (workspace_id, id)")


def lookups() -> None:
    """The few questions asked before a workspace is known. Each returns identifiers only."""
    op.execute("CREATE SCHEMA IF NOT EXISTS estara_sys")
    fn = "LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, public"
    op.execute(
        f"""
        CREATE FUNCTION estara_sys.resolve_workspace(p_slug text) RETURNS uuid {fn} AS $$
          SELECT id FROM workspaces WHERE slug = p_slug AND status = 'active' $$;
        CREATE FUNCTION estara_sys.resolve_login(p_email text)
          RETURNS TABLE (workspace_id uuid, member_id uuid, slug varchar, name varchar) {fn} AS $$
          SELECT w.id, m.id, w.slug, w.company_name
          FROM team_members m JOIN workspaces w ON w.id = m.workspace_id
          WHERE lower(m.email) = lower(p_email) AND m.active AND w.status = 'active'
          ORDER BY w.company_name $$;
        CREATE FUNCTION estara_sys.resolve_token(p_hash text)
          RETURNS TABLE (workspace_id uuid, token_id uuid, kind varchar) {fn} AS $$
          SELECT t.workspace_id, t.id, t.kind
          FROM api_tokens t JOIN workspaces w ON w.id = t.workspace_id
          WHERE t.token_hash = p_hash AND t.revoked_at IS NULL AND w.status = 'active' $$;
        CREATE FUNCTION estara_sys.active_workspaces() RETURNS SETOF uuid {fn} AS $$
          SELECT id FROM workspaces WHERE status = 'active' ORDER BY id $$;
        CREATE FUNCTION estara_sys.purge_audit(p_days integer) RETURNS integer
          LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public AS $$
          DECLARE n integer; ws uuid := {WS};
          BEGIN
            IF ws IS NULL THEN RAISE EXCEPTION 'no workspace selected'; END IF;
            -- never younger than 24 months, whatever is asked for
            DELETE FROM audit_log WHERE workspace_id = ws
              AND created_at < now() - make_interval(days => greatest(p_days, 730));
            GET DIAGNOSTICS n = ROW_COUNT;
            RETURN n;
          END $$;
        """
    )
    op.execute("REVOKE ALL ON ALL FUNCTIONS IN SCHEMA estara_sys FROM PUBLIC")
    op.execute(f"GRANT USAGE ON SCHEMA estara_sys TO {APP_ROLE}")
    op.execute(f"GRANT EXECUTE ON ALL FUNCTIONS IN SCHEMA estara_sys TO {APP_ROLE}")


def visit_rules() -> None:
    """Only a signed-in, active staff member with the right role can confirm a visit."""
    op.execute("UPDATE visit_slots SET booked = least(greatest(booked, 0), capacity)")
    op.execute("ALTER TABLE visit_slots ADD CONSTRAINT ck_visit_slots_capacity "
               "CHECK (booked >= 0 AND booked <= capacity)")
    op.execute(
        "ALTER TABLE site_visits ADD CONSTRAINT ck_site_visits_status CHECK (status IN "
        "('requested','confirmed','completed','reschedule_requested','no_show','cancelled'))"
    )
    op.execute(
        "ALTER TABLE site_visits ADD CONSTRAINT ck_site_visits_confirmed_by CHECK "
        "(status <> 'confirmed' OR (confirmed_by_user_id IS NOT NULL AND confirmed_at IS NOT "
        "NULL))"
    )
    op.execute(
        """
        CREATE FUNCTION estara_visit_guard() RETURNS trigger LANGUAGE plpgsql AS $$
        DECLARE
          uid uuid := NULLIF(current_setting('app.user_id', true), '')::uuid;
          was text := CASE WHEN TG_OP = 'UPDATE' THEN OLD.status END;
          moved boolean := TG_OP = 'UPDATE' AND (OLD.scheduled_at IS DISTINCT FROM NEW.scheduled_at
                                                 OR OLD.slot_id IS DISTINCT FROM NEW.slot_id);
          by_changed boolean := NEW.confirmed_by_user_id IS NOT NULL AND
            (TG_OP = 'INSERT' OR OLD.confirmed_by_user_id IS DISTINCT FROM NEW.confirmed_by_user_id);
        BEGIN
          IF (NEW.status IN ('confirmed', 'completed', 'no_show') AND
              (was IS DISTINCT FROM NEW.status OR moved)) OR by_changed THEN
            IF uid IS NULL OR NOT EXISTS (
              SELECT 1 FROM team_members m JOIN roles r ON r.name = m.role
              WHERE m.id = uid AND m.active AND m.workspace_id = NEW.workspace_id
                AND r.permissions ? 'visits.confirm'
            ) THEN
              RAISE EXCEPTION 'visit_confirmation_requires_staff' USING ERRCODE = '42501';
            END IF;
            IF (NEW.status = 'confirmed' AND (was IS DISTINCT FROM 'confirmed' OR by_changed))
               AND NEW.confirmed_by_user_id IS DISTINCT FROM uid THEN
              RAISE EXCEPTION 'visit_confirmed_by_must_be_the_signed_in_user'
                USING ERRCODE = '42501';
            END IF;
            IF NEW.status IN ('completed', 'no_show') AND NEW.confirmed_by_user_id IS NULL THEN
              RAISE EXCEPTION 'visit_must_be_confirmed_first' USING ERRCODE = '23514';
            END IF;
          END IF;
          RETURN NEW;
        END $$;
        CREATE TRIGGER visit_guard BEFORE INSERT OR UPDATE ON site_visits
          FOR EACH ROW EXECUTE FUNCTION estara_visit_guard();

        CREATE FUNCTION estara_visit_trail() RETURNS trigger LANGUAGE plpgsql AS $$
        DECLARE
          uid uuid := NULLIF(current_setting('app.user_id', true), '')::uuid;
          was text := CASE WHEN TG_OP = 'UPDATE' THEN OLD.status END;
        BEGIN
          IF was IS DISTINCT FROM NEW.status THEN
            INSERT INTO visit_status_history (workspace_id, visit_id, from_status, to_status,
                                              user_id)
            VALUES (NEW.workspace_id, NEW.id, was, NEW.status, uid);
            INSERT INTO audit_log (id, workspace_id, actor_id, actor_label, action, entity,
                                   entity_id, detail, created_at)
            VALUES (gen_random_uuid(), NEW.workspace_id, uid,
                    coalesce((SELECT email FROM team_members WHERE id = uid), 'system'),
                    'visit.' || NEW.status, 'visit', NEW.id::text,
                    jsonb_build_object('from', was, 'scheduled_at', NEW.scheduled_at), now());
          END IF;
          RETURN NULL;
        END $$;
        CREATE TRIGGER visit_trail AFTER INSERT OR UPDATE ON site_visits
          FOR EACH ROW EXECUTE FUNCTION estara_visit_trail();
        """
    )


def record_keeping() -> None:
    op.execute(
        "ALTER TABLE call_recordings ADD CONSTRAINT ck_call_recordings_max_90_days CHECK "
        "(storage_key IS NULL OR (expires_at IS NOT NULL AND consent_id IS NOT NULL "
        "AND expires_at <= created_at + interval '90 days 1 minute'))"
    )
    op.execute(
        """
        CREATE FUNCTION estara_unit_history() RETURNS trigger LANGUAGE plpgsql AS $$
        DECLARE uid uuid := NULLIF(current_setting('app.user_id', true), '')::uuid;
        BEGIN
          IF OLD.price_amount IS DISTINCT FROM NEW.price_amount THEN
            INSERT INTO unit_history (workspace_id, property_id, field, old_value, new_value,
                                      user_id)
            VALUES (NEW.workspace_id, NEW.id, 'price', OLD.currency || ' ' || OLD.price_amount,
                    NEW.currency || ' ' || NEW.price_amount, uid);
          END IF;
          IF OLD.availability IS DISTINCT FROM NEW.availability THEN
            INSERT INTO unit_history (workspace_id, property_id, field, old_value, new_value,
                                      user_id)
            VALUES (NEW.workspace_id, NEW.id, 'availability', OLD.availability,
                    NEW.availability, uid);
          END IF;
          IF OLD.possession_date IS DISTINCT FROM NEW.possession_date THEN
            INSERT INTO unit_history (workspace_id, property_id, field, old_value, new_value,
                                      user_id)
            VALUES (NEW.workspace_id, NEW.id, 'possession', OLD.possession_date::text,
                    NEW.possession_date::text, uid);
          END IF;
          RETURN NULL;
        END $$;
        CREATE TRIGGER unit_history AFTER UPDATE ON properties
          FOR EACH ROW EXECUTE FUNCTION estara_unit_history();

        CREATE FUNCTION estara_lead_contact() RETURNS trigger LANGUAGE plpgsql AS $$
        DECLARE
          tel text := NULLIF(regexp_replace(coalesce(NEW.phone, ''), '\\D', '', 'g'), '');
          mail text := NULLIF(lower(trim(coalesce(NEW.email, ''))), '');
          cid uuid;
        BEGIN
          IF length(tel) < 7 THEN tel := NULL; END IF;
          IF tel IS NULL AND mail IS NULL AND NEW.contact_id IS NULL
             AND NEW.full_name IS NULL THEN
            RETURN NEW;
          END IF;
          SELECT contact_id INTO cid FROM contact_points
            WHERE workspace_id = NEW.workspace_id AND kind = 'phone' AND value = tel;
          IF cid IS NULL THEN
            SELECT contact_id INTO cid FROM contact_points
              WHERE workspace_id = NEW.workspace_id AND kind = 'email' AND value = mail;
          END IF;
          cid := coalesce(cid, NEW.contact_id);
          IF cid IS NULL THEN
            INSERT INTO contacts (workspace_id, full_name) VALUES (NEW.workspace_id, NEW.full_name)
              RETURNING id INTO cid;
          ELSIF NEW.full_name IS NOT NULL THEN
            UPDATE contacts SET full_name = NEW.full_name, updated_at = now()
              WHERE id = cid AND full_name IS DISTINCT FROM NEW.full_name;
          END IF;
          IF tel IS NOT NULL THEN
            INSERT INTO contact_points (workspace_id, contact_id, kind, value)
              VALUES (NEW.workspace_id, cid, 'phone', tel) ON CONFLICT DO NOTHING;
          END IF;
          IF mail IS NOT NULL THEN
            INSERT INTO contact_points (workspace_id, contact_id, kind, value)
              VALUES (NEW.workspace_id, cid, 'email', mail) ON CONFLICT DO NOTHING;
          END IF;
          NEW.contact_id := cid;
          RETURN NEW;
        END $$;
        CREATE TRIGGER lead_contact BEFORE INSERT OR UPDATE OF phone, email, full_name ON leads
          FOR EACH ROW EXECUTE FUNCTION estara_lead_contact();
        UPDATE leads SET full_name = full_name;
        """
    )


def downgrade() -> None:
    raise NotImplementedError(
        "0007 moves data into workspaces and cannot be undone in place. Restore the backup "
        "taken before upgrading (docs/DATABASE_MIGRATIONS.md)."
    )

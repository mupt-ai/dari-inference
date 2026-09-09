import os
import subprocess
import sys
from pathlib import Path


REPO_ROOT = Path(__file__).resolve().parents[2]
SAVINGS_BILLING_REVISION = "218d81a319ba"
SAVINGS_BILLING_PREDECESSOR = "d97dddcde8de"


def render_migration_sql(*command: str) -> str:
    env = os.environ | {
        "DATABASE_URL": "postgresql://agent_host_app:agent_host_dev@localhost/agent_host",
    }
    result = subprocess.run(
        [
            sys.executable,
            "-m",
            "alembic",
            "-c",
            "libs/db/alembic.ini",
            *command,
        ],
        capture_output=True,
        check=True,
        cwd=REPO_ROOT,
        env=env,
        text=True,
    )
    return result.stdout


def render_upgrade_sql() -> str:
    return render_migration_sql("upgrade", "head", "--sql")


def test_retired_catalog_migration_drops_view_before_table_and_restores_grants() -> None:
    upgrade_sql = render_migration_sql("upgrade", "6b1e2f0c9a47:049441f79155", "--sql")
    downgrade_sql = render_migration_sql("downgrade", "049441f79155:6b1e2f0c9a47", "--sql")

    assert upgrade_sql.index("DROP VIEW diagnostics.router_templates") < upgrade_sql.index(
        "DROP TABLE router_templates"
    )
    assert downgrade_sql.index("CREATE TABLE router_templates") < downgrade_sql.index(
        "CREATE VIEW diagnostics.router_templates"
    )
    assert "WITH (security_barrier = true)" in downgrade_sql
    assert (
        "GRANT SELECT ON diagnostics.router_templates TO agent_host_human_diagnostics_reader"
        in downgrade_sql
    )
    assert "DROP TABLE model_routers" not in upgrade_sql


def test_provider_credential_cleanup_replaces_diagnostics_view_around_column_drop() -> (
    None
):
    upgrade_sql = render_migration_sql(
        "upgrade",
        "2a3122419286:90d5d5991023",
        "--sql",
    )
    downgrade_sql = render_migration_sql(
        "downgrade",
        "90d5d5991023:2a3122419286",
        "--sql",
    )

    managed_backfill = "INSERT INTO public.model_router_provider_credential_bindings"
    guard = "Active router provider credentials have not been fully migrated"
    drop_view = "DROP VIEW IF EXISTS diagnostics.model_routers"
    drop_column = "DROP COLUMN provider_keys_kms_key_name"
    create_view = "CREATE VIEW diagnostics.model_routers"
    grant_view = "GRANT SELECT ON diagnostics.model_routers"
    assert upgrade_sql.index(managed_backfill) < upgrade_sql.index(guard)
    assert "binding.provider = enabled.provider" in upgrade_sql
    assert "router.provider_keys_ciphertext IS NULL" in upgrade_sql
    assert upgrade_sql.index(guard) < upgrade_sql.index(drop_view)
    assert upgrade_sql.index(drop_view) < upgrade_sql.index(create_view)
    assert upgrade_sql.index(create_view) < upgrade_sql.index(drop_column)
    assert upgrade_sql.index(create_view) < upgrade_sql.index(grant_view)
    assert (
        "provider_keys_kms_key_name"
        not in upgrade_sql[
            upgrade_sql.index(create_view) : upgrade_sql.index(grant_view)
        ]
    )

    add_column = "ADD COLUMN provider_keys_kms_key_name"
    assert downgrade_sql.index(add_column) < downgrade_sql.index(drop_view)
    assert (
        "provider_keys_kms_key_name"
        in downgrade_sql[
            downgrade_sql.index(create_view) : downgrade_sql.index(grant_view)
        ]
    )


def test_skill_evidence_downgrade_converts_populated_rows_before_constraint() -> None:
    sql = render_migration_sql(
        "downgrade",
        "24fd6164b476:2d7cd679e9ae",
        "--sql",
    )

    conversion = "UPDATE routing_tool_skill_events SET evidence_source = CASE"
    restored_constraint = (
        "ALTER TABLE routing_tool_skill_events ADD CONSTRAINT "
        "ck_routing_tool_skill_events_source_valid"
    )
    assert conversion in sql
    assert "WHEN evidence_source = 'skill_content_injection'" in sql
    assert "THEN 'codex_explicit_injection'" in sql
    assert "WHEN evidence_source = 'skill_tool_activation'" in sql
    assert "THEN 'anthropic_skill_activation'" in sql
    assert "WHEN evidence_source = 'skill_command_expansion'" in sql
    assert "THEN 'chat_skill_loader_tool'" in sql
    assert sql.index(conversion) < sql.index(restored_constraint)


def test_skill_file_read_migration_enforces_distinct_event_pairing() -> None:
    upgrade_sql = render_migration_sql(
        "upgrade",
        "9bd8641fada2:24e8be568b52",
        "--sql",
    )
    downgrade_sql = render_migration_sql(
        "downgrade",
        "24e8be568b52:9bd8641fada2",
        "--sql",
    )

    assert "'tool_call', 'skill_use', 'skill_load'" in upgrade_sql
    assert "'skill_tool_activation', 'skill_file_read'" in upgrade_sql
    assert "ck_routing_tool_skill_events_load_source_pair" in upgrade_sql
    deletion = "DELETE FROM routing_tool_skill_events"
    restored_constraint = (
        "ALTER TABLE routing_tool_skill_events ADD CONSTRAINT "
        "ck_routing_tool_skill_events_type_valid"
    )
    assert deletion in downgrade_sql
    assert downgrade_sql.index(deletion) < downgrade_sql.index(restored_constraint)


def test_human_diagnostics_migration_exposes_all_application_tables_safely() -> None:
    sql = render_migration_sql(
        "upgrade",
        "24fd6164b476:75a7a4d167d1",
        "--sql",
    )

    expected_views = {
        "cost_events",
        "eval_scores",
        "evals",
        "model_router_enabled_models",
        "model_router_eval_imports",
        "model_routers",
        "organization_api_keys",
        "organization_billing_subscriptions",
        "organization_credentials",
        "organization_credit_grants",
        "organization_invitations",
        "organization_memberships",
        "organizations",
        "router_templates",
        "routing_model_catalog_entries",
        "routing_prefix_entries",
        "routing_requests",
        "routing_tool_result_observations",
        "routing_tool_skill_events",
        "users",
    }

    assert "CREATE ROLE agent_host_human_diagnostics_reader NOLOGIN" in sql
    assert "CREATE SCHEMA diagnostics" in sql
    for view_name in expected_views:
        assert f"CREATE VIEW diagnostics.{view_name}" in sql

    assert "request_blob_key" in sql
    assert "request_blob_format" in sql
    assert "provider_keys_kms_key_name" in sql
    assert "kms_key_name" in sql
    assert "credential_id" in sql
    assert "key_hash" not in sql
    assert "value_fingerprint" not in sql
    assert "ciphertext" not in sql
    assert "provider_keys_ciphertext" not in sql
    assert "SELECT *" not in sql
    assert "GRANT SELECT ON ALL TABLES IN SCHEMA diagnostics" in sql
    assert "GRANT SELECT ON ALL TABLES IN SCHEMA public" not in sql
    assert (
        'GRANT agent_host_human_diagnostics_reader TO "production-db-readers@mupt.ai"'
    ) in sql


def test_human_diagnostics_group_grant_followup_is_reversible() -> None:
    upgrade_sql = render_migration_sql(
        "upgrade",
        "75a7a4d167d1:f8b4e2c19d67",
        "--sql",
    )
    downgrade_sql = render_migration_sql(
        "downgrade",
        "f8b4e2c19d67:75a7a4d167d1",
        "--sql",
    )

    assert "rolname = 'agent_host_human_diagnostics_reader'" in upgrade_sql
    assert "rolname = 'production-db-readers@mupt.ai'" in upgrade_sql
    assert (
        'GRANT agent_host_human_diagnostics_reader TO "production-db-readers@mupt.ai"'
        in upgrade_sql
    )
    assert (
        "REVOKE agent_host_human_diagnostics_reader FROM "
        '"production-db-readers@mupt.ai"' in downgrade_sql
    )


def test_lease_context_default_migration_flips_existing_rows() -> None:
    upgrade_sql = render_migration_sql(
        "upgrade",
        "0ee3d339fe83:9bd8641fada2",
        "--sql",
    )
    downgrade_sql = render_migration_sql(
        "downgrade",
        "9bd8641fada2:0ee3d339fe83",
        "--sql",
    )

    assert (
        "ALTER TABLE model_routers ALTER COLUMN lease_context_enabled SET DEFAULT true"
    ) in upgrade_sql
    assert (
        "UPDATE model_routers SET lease_context_enabled = true "
        "WHERE lease_context_enabled = false"
    ) in upgrade_sql
    assert (
        "ALTER TABLE model_routers ALTER COLUMN lease_context_enabled SET DEFAULT false"
    ) in downgrade_sql


def test_migration_sql_adds_message_sequence_numbers_and_file_columns() -> None:
    sql = render_upgrade_sql()

    assert "CREATE TABLE users" in sql
    assert "ALTER TABLE users ADD COLUMN access_status" in sql
    assert "UPDATE users SET access_granted_at = created_at" in sql
    assert "ck_users_access_status_valid" in sql
    assert "fk_users_access_granted_by_user_id_users" in sql
    assert "CREATE TABLE organizations" in sql
    assert "CREATE TABLE organization_credit_grants" in sql
    assert (
        "CREATE UNIQUE INDEX uq_organization_credit_grants_stripe_checkout_session "
        "ON organization_credit_grants (source_type, source_id) "
        "WHERE source_type = 'stripe_checkout_session'"
    ) in sql
    assert (
        "CREATE UNIQUE INDEX uq_organization_credit_grants_stripe_invoice "
        "ON organization_credit_grants (source_type, source_id) "
        "WHERE source_type = 'stripe_invoice'"
    ) in sql
    assert "ALTER TABLE organizations ADD COLUMN credit_limit_usd" not in sql
    assert "CREATE TABLE organization_api_keys" in sql
    assert (
        "ALTER TABLE organization_api_keys ADD COLUMN attributed_to_user_id TEXT" in sql
    )
    assert "UPDATE organization_api_keys AS api_key" in sql
    assert "FROM organization_memberships AS membership" in sql
    assert "membership.organization_id = api_key.organization_id" in sql
    assert "membership.user_id = api_key.attributed_to_user_id" in sql
    assert "fk_organization_api_keys_attribution_membership" in sql
    assert "SET attributed_to_user_id = NULL" in sql
    assert "WHERE created_for_user_id IS NOT NULL" in sql
    assert "AND attributed_to_user_id IS NOT NULL" in sql
    assert "ck_organization_api_keys_user_identity_exclusive" in sql
    assert "created_for_user_id IS NULL OR attributed_to_user_id IS NULL" in sql
    assert (
        "CREATE INDEX ix_organization_api_keys_attributed_to_user_id "
        "ON organization_api_keys (attributed_to_user_id)"
    ) in sql
    assert "ALTER TABLE routing_requests ADD COLUMN api_key_id TEXT" in sql
    assert "ALTER TABLE routing_requests ADD COLUMN attributed_user_id TEXT" in sql
    assert "fk_routing_requests_api_key_id_organization_api_keys" in sql
    assert "fk_routing_requests_attributed_user_id_users" in sql
    assert (
        "CREATE INDEX ix_routing_requests_api_key_id_created_at "
        "ON routing_requests (api_key_id, created_at)"
    ) in sql
    assert (
        "CREATE INDEX ix_routing_requests_org_attributed_user_created_at "
        "ON routing_requests (organization_id, attributed_user_id, created_at)"
    ) in sql
    assert "CREATE TABLE organization_credentials" in sql
    assert "CREATE TABLE routing_model_catalog_entries" in sql
    assert (
        "ALTER TABLE routing_model_catalog_entries ADD COLUMN cached_input_cost_per_mtok"
        in sql
    )
    assert (
        "ALTER TABLE routing_model_catalog_entries ADD COLUMN cache_write_cost_per_mtok"
        in sql
    )
    assert (
        "ALTER TABLE routing_model_catalog_entries ADD COLUMN catalog_entry_id" in sql
    )
    assert "ALTER TABLE routing_model_catalog_entries ADD COLUMN organization_id" in sql
    assert "ALTER TABLE routing_model_catalog_entries ADD COLUMN credential_id" in sql
    assert "fk_routing_model_catalog_entries_credential_id_org_credentials" in sql
    assert "uq_routing_model_catalog_entries_organization_id_id" in sql
    assert "openai/gpt-4.1-mini" in sql
    assert "anthropic/claude-fable-5" in sql
    assert "ck_public_benchmark_model_aliases_scale_requires_eval_id" in sql
    assert "SET thinking_level = CASE" in sql
    assert "LOWER(upstream_label) LIKE '% xhigh'" in sql
    assert "LOWER(upstream_label) LIKE '%-high'" in sql
    assert "LOWER(upstream_label) LIKE '%non-reasoning%'" in sql
    assert "DROP TABLE public_benchmark_model_aliases" in sql
    assert "CREATE TABLE model_router_enabled_models" in sql
    assert "fk_router_enabled_models_model_id_catalog" in sql
    assert "jsonb_array_elements_text" in sql
    assert "ALTER TABLE model_routers DROP COLUMN enabled_models" in sql
    assert "ALTER TABLE model_router_enabled_models ADD COLUMN provider TEXT" in sql
    assert "ELSE split_part(model_id, '/', 1) END WHERE provider IS NULL" in sql
    assert (
        "WHEN model_id IN ('deepseek-ai/DeepSeek-V4-Pro-0813', "
        "'deepseek-ai/DeepSeek-V4-Flash-0731', 'moonshotai/Kimi-K3', "
        "'zai-org/GLM-5.2') THEN 'fireworks'" in sql
    )
    assert "SET fast_mode = new_row.fast_mode OR old_row.fast_mode" in sql
    assert (
        "SET native_model_id = CASE "
        "WHEN position('/' in id) > 0 THEN substr(id, position('/' in id) + 1) "
        "ELSE id END "
        "WHERE native_model_id IS NULL"
    ) in sql
    assert "UPDATE router_templates SET config_json = jsonb_set" in sql
    assert "jsonb_build_object('zai-org/GLM-5.2', 'fireworks')" in sql
    assert "ALTER TABLE routing_prefix_entries ADD COLUMN provider TEXT" in sql
    assert (
        "ALTER TABLE model_router_enabled_models ALTER COLUMN provider SET NOT NULL"
        in sql
    )
    assert "UPDATE model_routers AS router" in sql
    assert "FROM model_router_enabled_models AS enabled" in sql
    assert "AND enabled.model_id LIKE 'baseten/%'" in sql
    assert "DELETE FROM eval_scores AS score" in sql
    assert "UPDATE eval_scores AS score" in sql
    assert "SET metadata_json = metadata_json - 'benchmark_id'" in sql
    assert "ALTER TABLE evals DROP COLUMN visibility" in sql
    assert "ALTER TABLE evals DROP COLUMN source_kind" in sql
    assert "baseten/deepseek-ai/DeepSeek-V4-Pro" in sql
    assert "fireworks/deepseek-ai/DeepSeek-V4-Pro" in sql
    assert "DELETE FROM routing_prefix_entries WHERE model LIKE 'baseten/%'" in sql
    assert (
        "DELETE FROM model_router_enabled_models WHERE model_id LIKE 'baseten/%'" in sql
    )
    assert "DELETE FROM routing_model_catalog_entries WHERE provider = 'baseten'" in sql
    assert "CREATE TABLE organization_billing_subscriptions" in sql
    assert ("ALTER TABLE routing_requests ADD COLUMN request_blob_format TEXT") in sql
    assert (
        "UPDATE routing_requests SET request_blob_format = 'chat_projection_v1' "
        "WHERE request_blob_key IS NOT NULL"
    ) in sql
    assert "request_blob_format TEXT DEFAULT" not in sql
    assert (
        "UPDATE routing_requests SET request_blob_format = 'chat_projection_v1' "
        "WHERE request_blob_key IS NOT NULL AND request_blob_format IS NULL"
    ) in sql
    assert "uq_organization_billing_subscriptions_provider_subscription_id" in sql
    assert "CREATE TABLE organization_invitations" in sql
    assert "CREATE TABLE organization_memberships" in sql
    assert (
        "ALTER TABLE agents ADD CONSTRAINT fk_agents_active_version_id_versions" in sql
    )
    assert (
        "ALTER TABLE sessions ADD CONSTRAINT fk_sessions_last_message_id_messages"
        in sql
    )
    assert "CREATE TABLE source_snapshots" in sql
    assert "ALTER TABLE versions ADD COLUMN source_snapshot_id TEXT" in sql
    assert "ALTER TABLE files ADD COLUMN bucket TEXT" in sql
    assert "ALTER TABLE files ADD COLUMN created_by_principal_id TEXT" in sql
    assert "CREATE INDEX ix_files_created_by_principal_id ON files" in sql
    assert (
        "ALTER TABLE versions ADD CONSTRAINT "
        "fk_versions_source_snapshot_id_source_snapshots"
    ) in sql
    assert "ALTER TABLE messages ADD COLUMN sequence_number INTEGER" in sql
    assert (
        "ALTER TABLE messages ADD CONSTRAINT "
        "ck_messages_sequence_number_positive CHECK (sequence_number >= 1)"
    ) in sql
    assert (
        "ALTER TABLE messages ADD CONSTRAINT "
        "uq_messages_session_id_sequence_number UNIQUE (session_id, sequence_number)"
    ) in sql
    assert "CREATE TABLE message_events" in sql
    assert "DROP TABLE message_events" in sql
    assert "ALTER TABLE session_events ADD COLUMN id TEXT" in sql
    assert "message.status_changed" in sql
    assert "session.status_changed" in sql
    assert "assistant.message_completed" in sql
    assert "jsonb_array_elements" in sql
    assert "ORDER BY ordinal DESC" in sql
    assert "tool.call_completed" in sql
    assert "ux_session_events_session_id_dedup_key" in sql
    assert "sha256(convert_to((data::jsonb)::text, 'UTF8'))" in sql
    assert "DELETE FROM session_events" in sql
    assert "duplicate_number > 1" in sql
    assert "ALTER TABLE agents ADD COLUMN organization_id TEXT" in sql
    assert "ALTER TABLE agents ADD COLUMN name_normalized TEXT" in sql
    assert "ix_agents_organization_name_normalized" in sql
    assert "UPDATE agents SET name_normalized = name" in sql
    assert "ALTER TABLE agents ALTER COLUMN organization_id SET NOT NULL" in sql
    assert "DROP INDEX ix_agents_owner_principal_id" in sql
    assert (
        "ALTER TABLE agents ADD CONSTRAINT fk_agents_organization_id_organizations"
    ) in sql
    assert "ALTER TABLE sessions ADD COLUMN organization_id TEXT" in sql
    assert "UPDATE sessions" in sql
    assert "ALTER TABLE sessions ALTER COLUMN organization_id SET NOT NULL" in sql
    assert "ALTER TABLE sessions ADD COLUMN name TEXT" in sql
    assert "ALTER TABLE session_sandboxes ADD COLUMN name TEXT" in sql
    assert "UPDATE session_sandboxes" in sql
    assert "WHEN 'E2B' THEN 'e2b'" in sql
    assert "ALTER TABLE source_snapshots ADD COLUMN organization_id TEXT" in sql
    assert "UPDATE source_snapshots" in sql
    assert (
        "ALTER TABLE source_snapshots ALTER COLUMN organization_id SET NOT NULL" in sql
    )
    assert "ALTER TABLE source_snapshots ADD COLUMN created_by_api_key_id TEXT" in sql
    assert "ALTER TABLE versions ADD COLUMN created_by_api_key_id TEXT" in sql
    assert "ALTER TABLE versions ADD COLUMN runtime_image_ref TEXT" in sql
    assert "ALTER TABLE versions ADD COLUMN runtime_image_digest TEXT" in sql
    assert "CREATE TABLE prepared_runtime_refs" in sql
    assert "ALTER TABLE agents DROP COLUMN owner_principal_id" in sql
    assert "ALTER TABLE source_snapshots DROP COLUMN created_by_principal_id" in sql
    assert "ALTER TABLE versions DROP COLUMN created_by_principal_id" in sql
    assert "CREATE TABLE session_runtime_states" in sql
    assert "fk_session_runtime_states_session_id_sessions" in sql
    assert "ck_session_runtime_states_harness_kind_non_empty" in sql
    assert "CREATE TABLE session_executions" not in sql
    assert "DROP TABLE session_executions" not in sql


def test_savings_billing_migration_is_one_reversible_schema_delta() -> None:
    upgrade_sql = render_migration_sql(
        "upgrade",
        f"{SAVINGS_BILLING_PREDECESSOR}:{SAVINGS_BILLING_REVISION}",
        "--sql",
    )
    downgrade_sql = render_migration_sql(
        "downgrade",
        f"{SAVINGS_BILLING_REVISION}:{SAVINGS_BILLING_PREDECESSOR}",
        "--sql",
    )

    billing_tables = {
        "billing_funding_receipts",
        "billing_purchase_operations",
        "metronome_webhook_receipts",
        "organization_billing_state",
        "routing_billing_events",
        "routing_request_leases",
    }
    for table_name in billing_tables:
        assert f"CREATE TABLE {table_name}" in upgrade_sql
        assert f"DROP TABLE {table_name}" in downgrade_sql

    for column_name in (
        "billing_policy_version",
        "billing_terminal_outcome",
        "billing_provider_attempts",
        "admitted_at",
        "billing_reconciliation_attempted_at",
    ):
        assert f"ALTER TABLE routing_requests ADD COLUMN {column_name}" in upgrade_sql
        assert (
            f"ALTER TABLE routing_requests DROP COLUMN {column_name}" in downgrade_sql
        )

    for constraint_name in (
        "ck_routing_requests_billing_policy_version_valid",
        "ck_routing_requests_billing_admission_stamp_coherent",
        "ck_routing_requests_billing_terminal_outcome_valid",
        "ck_routing_requests_billing_reconciliation_attempt_coherent",
    ):
        assert constraint_name in upgrade_sql
        assert constraint_name in downgrade_sql

    for legacy_table in (
        "cost_events",
        "organization_credit_grants",
        "organization_billing_subscriptions",
    ):
        assert f"DROP TABLE {legacy_table}" not in upgrade_sql
        assert f"ALTER TABLE {legacy_table}" not in upgrade_sql
        assert f"DROP TABLE {legacy_table}" not in downgrade_sql
        assert f"ALTER TABLE {legacy_table}" not in downgrade_sql

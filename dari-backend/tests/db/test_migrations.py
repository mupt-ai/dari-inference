import os
import subprocess
import sys
from pathlib import Path


REPO_ROOT = Path(__file__).resolve().parents[2]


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


def test_retired_catalog_migration_drops_view_before_table_and_restores_grants() -> (
    None
):
    upgrade_sql = render_migration_sql("upgrade", "6b1e2f0c9a47:049441f79155", "--sql")
    downgrade_sql = render_migration_sql(
        "downgrade", "049441f79155:6b1e2f0c9a47", "--sql"
    )

    assert upgrade_sql.index(
        "DROP VIEW diagnostics.router_templates"
    ) < upgrade_sql.index("DROP TABLE router_templates")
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


def test_per_provider_subscription_migration_backfills_router_switches() -> None:
    upgrade_sql = render_migration_sql(
        "upgrade",
        "3f7c2a9d1b84:b5f333cd1a82",
        "--sql",
    )
    downgrade_sql = render_migration_sql(
        "downgrade",
        "b5f333cd1a82:3f7c2a9d1b84",
        "--sql",
    )

    add_binding = (
        "ALTER TABLE model_router_provider_credential_bindings "
        "ADD COLUMN subscription BOOLEAN DEFAULT false NOT NULL"
    )
    add_enabled = (
        "ALTER TABLE model_router_enabled_models "
        "ADD COLUMN subscription_api_fallback BOOLEAN DEFAULT false NOT NULL"
    )
    binding_backfill = "SET subscription = true"
    enabled_backfill = "SET subscription_api_fallback = true"
    create_view = "CREATE VIEW diagnostics.model_routers"
    grant_view = "GRANT SELECT ON diagnostics.model_routers"
    assert upgrade_sql.index(add_binding) < upgrade_sql.index(binding_backfill)
    assert upgrade_sql.index(add_enabled) < upgrade_sql.index(enabled_backfill)
    binding_update = upgrade_sql[
        upgrade_sql.index(binding_backfill) : upgrade_sql.index(enabled_backfill)
    ]
    assert "router.personal_oauth_enabled" in binding_update
    assert "personal_oauth_fallback_enabled" not in binding_update
    assert "binding.provider IN ('anthropic', 'openai')" in binding_update
    enabled_update = upgrade_sql[
        upgrade_sql.index(enabled_backfill) : upgrade_sql.index(create_view)
    ]
    assert "router.personal_oauth_enabled" in enabled_update
    assert "router.personal_oauth_fallback_enabled" in enabled_update
    assert "enabled.provider IN ('anthropic', 'openai')" in enabled_update
    # The diagnostics view stops selecting the old columns so a later release
    # can drop them; the downgrade restores them.
    assert (
        "personal_oauth"
        not in upgrade_sql[
            upgrade_sql.index(create_view) : upgrade_sql.index(grant_view)
        ]
    )
    assert (
        "personal_oauth_fallback_enabled"
        in downgrade_sql[
            downgrade_sql.index(create_view) : downgrade_sql.index(grant_view)
        ]
    )
    assert "DROP COLUMN subscription_api_fallback" in downgrade_sql


def test_full_migration_chain_renders_offline() -> None:
    sql = render_migration_sql("upgrade", "head", "--sql")

    assert "CREATE TABLE alembic_version" in sql

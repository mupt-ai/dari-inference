"""add routing service writer

The routing service will read and write Postgres directly over its own
login. This role holds exactly what it needs: reads of the organization,
router, credential, catalog and billing tables, and writes to the request
log, Link, and routing state tables. Column lists narrow a privilege to
those columns. Terraform creates the login user; it is granted the role
here when it exists.

routing_leases is left out on purpose: hosted routing never reads or writes
it (its only caller was the never-enabled router shadow experiment), and its
internal endpoints are being removed.
"""

from alembic import op

revision = "328806275b6e"
down_revision = "c249f15b43a9"
branch_labels = None
depends_on = None

WRITER_ROLE = "routing_service_writer"
WRITER_USER = "routing_service"

READ = ("SELECT",)
APPEND = ("SELECT", "INSERT")
READ_WRITE = ("SELECT", "INSERT", "UPDATE", "DELETE")

TABLE_PRIVILEGES = {
    "users": ("SELECT (id, supabase_user_id, email, display_name)",),
    "organizations": READ,
    "organization_memberships": READ,
    "model_router_provider_credential_bindings": READ,
    "model_router_enabled_models": READ,
    "routing_model_catalog_entries": READ,
    "evals": READ,
    "eval_scores": READ,
    "organization_credit_grants": READ,
    "organization_billing_subscriptions": READ,
    "organization_api_keys": ("SELECT", "UPDATE (last_used_at)"),
    "model_routers": APPEND,
    "organization_credentials": ("SELECT", "INSERT", "UPDATE"),
    "cost_events": APPEND,
    "routing_prefix_entries": READ_WRITE,
    "routing_session_pins": READ_WRITE,
    "link_tokens": READ_WRITE,
    "routing_requests": ("SELECT", "INSERT", "UPDATE (conversation_title)"),
    "routing_tool_skill_events": APPEND,
    "routing_tool_result_observations": APPEND,
    "routing_git_events": APPEND,
    "link_usage": APPEND,
    "link_apps": APPEND,
    "link_grants": ("SELECT", "INSERT", "UPDATE"),
}


def upgrade() -> None:
    """Create the role the routing service reads and writes through."""
    op.execute(
        f"""
        DO $migration$
        BEGIN
            IF NOT EXISTS (
                SELECT 1 FROM pg_roles WHERE rolname = '{WRITER_ROLE}'
            ) THEN
                CREATE ROLE {WRITER_ROLE} NOLOGIN;
            END IF;
            EXECUTE format(
                'GRANT CONNECT ON DATABASE %I TO {WRITER_ROLE}',
                current_database()
            );
        END
        $migration$;
        """
    )
    op.execute(f"GRANT USAGE ON SCHEMA public TO {WRITER_ROLE}")
    for table, privileges in TABLE_PRIVILEGES.items():
        op.execute(
            f"GRANT {', '.join(privileges)} ON public.{table} TO {WRITER_ROLE}"
        )
    op.execute(
        f"""
        DO $migration$
        BEGIN
            IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = '{WRITER_USER}') THEN
                EXECUTE 'GRANT {WRITER_ROLE} TO {WRITER_USER}';
            END IF;
        END
        $migration$;
        """
    )


def downgrade() -> None:
    """Drop the routing service writer role."""
    op.execute(
        f"""
        DO $migration$
        BEGIN
            IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = '{WRITER_ROLE}') THEN
                EXECUTE format(
                    'REVOKE CONNECT ON DATABASE %I FROM {WRITER_ROLE}',
                    current_database()
                );
                -- Every grant it holds in this database.
                DROP OWNED BY {WRITER_ROLE};
                DROP ROLE {WRITER_ROLE};
            END IF;
        END
        $migration$;
        """
    )

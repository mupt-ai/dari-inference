"""add routing activity reader

The routing service serves Activity from the gateway's open-source queries
over its own read-only connection. This role holds exactly what those
queries read: the request log tables, and the names of routers, API keys,
and people (never key hashes or router secrets). Terraform creates the
login user; it is granted the role here when it exists.
"""

from alembic import op

revision = "02c03de90741"
down_revision = "a8932823be93"
branch_labels = None
depends_on = None

READER_ROLE = "routing_activity_reader"
READER_USER = "routing_activity"

WHOLE_TABLES = (
    "routing_requests",
    "routing_tool_skill_events",
    "routing_tool_result_observations",
)
TABLE_COLUMNS = {
    "model_routers": ("id", "organization_id", "name", "zdr"),
    "organization_api_keys": (
        "id",
        "organization_id",
        "label",
        "key_prefix",
        "created_for_user_id",
        "attributed_to_user_id",
        "expires_at",
        "revoked_at",
    ),
    "users": ("id", "email", "display_name"),
}


def upgrade() -> None:
    """Create the read-only role Activity reads through."""
    op.execute(
        f"""
        DO $migration$
        BEGIN
            IF NOT EXISTS (
                SELECT 1 FROM pg_roles WHERE rolname = '{READER_ROLE}'
            ) THEN
                CREATE ROLE {READER_ROLE} NOLOGIN;
            END IF;
            EXECUTE format(
                'GRANT CONNECT ON DATABASE %I TO {READER_ROLE}',
                current_database()
            );
        END
        $migration$;
        """
    )
    op.execute(f"GRANT USAGE ON SCHEMA public TO {READER_ROLE}")
    for table in WHOLE_TABLES:
        op.execute(f"GRANT SELECT ON public.{table} TO {READER_ROLE}")
    for table, columns in TABLE_COLUMNS.items():
        op.execute(
            f"GRANT SELECT ({', '.join(columns)}) ON public.{table} TO {READER_ROLE}"
        )
    op.execute(
        f"""
        DO $migration$
        BEGIN
            IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = '{READER_USER}') THEN
                EXECUTE 'GRANT {READER_ROLE} TO {READER_USER}';
            END IF;
        END
        $migration$;
        """
    )


def downgrade() -> None:
    """Drop the Activity reader role."""
    op.execute(
        f"""
        DO $migration$
        BEGIN
            IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = '{READER_ROLE}') THEN
                EXECUTE format(
                    'REVOKE CONNECT ON DATABASE %I FROM {READER_ROLE}',
                    current_database()
                );
                -- Every grant it holds in this database.
                DROP OWNED BY {READER_ROLE};
                DROP ROLE {READER_ROLE};
            END IF;
        END
        $migration$;
        """
    )

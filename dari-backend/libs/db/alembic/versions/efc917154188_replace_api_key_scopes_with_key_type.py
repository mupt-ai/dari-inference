"""replace api key scopes with key type

Revision ID: efc917154188
Revises: ab12cd34ef56
"""

from __future__ import annotations

import json

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


revision = "efc917154188"
down_revision = "ab12cd34ef56"
branch_labels = None
depends_on = None

JSON_TYPE = postgresql.JSONB(astext_type=sa.Text()).with_variant(sa.JSON(), "sqlite")
KEY_TYPE_CHECK = "key_type in ('management', 'routing')"

_ORGANIZATION_API_KEYS = sa.table(
    "organization_api_keys",
    sa.column("id", sa.Text()),
    sa.column("scopes", JSON_TYPE),
    sa.column("key_type", sa.Text()),
    sa.column("revoked_at", sa.DateTime(timezone=True)),
)

_POSTGRES_BACKFILL_KEY_TYPE = """
WITH legacy_keys AS (
    SELECT
        id,
        jsonb_typeof(scopes) = 'array' AS is_array,
        scopes @> '["platform"]'::jsonb AS has_management,
        scopes @> '["routing"]'::jsonb AS has_routing,
        scopes <@ '["platform", "routing"]'::jsonb AS has_only_supported_types
    FROM organization_api_keys
)
UPDATE organization_api_keys AS api_key
SET
    key_type = CASE
        WHEN legacy_keys.is_array
            AND legacy_keys.has_only_supported_types
            AND legacy_keys.has_routing
            AND NOT legacy_keys.has_management
            THEN 'routing'
        ELSE 'management'
    END,
    revoked_at = CASE
        WHEN legacy_keys.is_array
            AND legacy_keys.has_only_supported_types
            AND legacy_keys.has_management <> legacy_keys.has_routing
            THEN api_key.revoked_at
        ELSE COALESCE(api_key.revoked_at, now())
    END
FROM legacy_keys
WHERE api_key.id = legacy_keys.id
"""


def upgrade() -> None:
    """Apply the migration."""
    op.add_column(
        "organization_api_keys", sa.Column("key_type", sa.Text(), nullable=True)
    )
    bind = op.get_bind()
    if bind.dialect.name == "postgresql":
        op.execute(_POSTGRES_BACKFILL_KEY_TYPE)
    else:
        _backfill_key_type_for_sqlite(bind)
    op.alter_column("organization_api_keys", "key_type", nullable=False)
    with op.batch_alter_table("organization_api_keys") as batch_op:
        batch_op.create_check_constraint(
            "ck_organization_api_keys_key_type_valid",
            KEY_TYPE_CHECK,
        )
    op.drop_column("organization_api_keys", "scopes")


def downgrade() -> None:
    """Revert the migration."""
    with op.batch_alter_table("organization_api_keys") as batch_op:
        batch_op.drop_constraint(
            "ck_organization_api_keys_key_type_valid", type_="check"
        )
    op.add_column(
        "organization_api_keys", sa.Column("scopes", JSON_TYPE, nullable=True)
    )
    bind = op.get_bind()
    if bind.dialect.name == "postgresql":
        op.execute(
            """
            UPDATE organization_api_keys
            SET scopes = CASE key_type
                WHEN 'routing' THEN '["routing"]'::jsonb
                ELSE '["platform"]'::jsonb
            END
            """
        )
    else:
        op.execute(
            """
            UPDATE organization_api_keys
            SET scopes = CASE key_type
                WHEN 'routing' THEN '["routing"]'
                ELSE '["platform"]'
            END
            """
        )
    op.alter_column("organization_api_keys", "scopes", nullable=False)
    op.drop_column("organization_api_keys", "key_type")


def _backfill_key_type_for_sqlite(bind: sa.Connection) -> None:
    rows = bind.execute(
        sa.select(
            _ORGANIZATION_API_KEYS.c.id,
            _ORGANIZATION_API_KEYS.c.scopes,
            _ORGANIZATION_API_KEYS.c.revoked_at,
        )
    ).mappings()
    for row in rows:
        key_type, should_revoke = _key_type_from_legacy_scopes(row["scopes"])
        update = (
            _ORGANIZATION_API_KEYS.update()
            .where(_ORGANIZATION_API_KEYS.c.id == row["id"])
            .values(key_type=key_type)
        )
        if should_revoke and row["revoked_at"] is None:
            update = update.values(revoked_at=sa.func.current_timestamp())
        bind.execute(update)


def _key_type_from_legacy_scopes(scopes: object) -> tuple[str, bool]:
    normalized = _normalized_legacy_scopes(scopes)
    if normalized == ("routing",):
        return "routing", False
    if normalized == ("platform",):
        return "management", False
    return "management", True


def _normalized_legacy_scopes(scopes: object) -> tuple[str, ...]:
    if isinstance(scopes, str):
        try:
            scopes = json.loads(scopes)
        except json.JSONDecodeError:
            return ()
    if not isinstance(scopes, list):
        return ()
    normalized: list[str] = []
    for scope in scopes:
        if not isinstance(scope, str):
            return ()
        value = scope.strip().lower()
        if not value:
            continue
        if value not in {"platform", "routing"}:
            return ()
        if value not in normalized:
            normalized.append(value)
    return tuple(normalized)

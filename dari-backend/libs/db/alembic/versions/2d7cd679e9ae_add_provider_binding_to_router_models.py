"""add provider binding to router models"""

from alembic import op
import sqlalchemy as sa

revision = "2d7cd679e9ae"
down_revision = "44aa9d7c4dc2"
branch_labels = None
depends_on = None

_MODEL_ID_RENAMES = (
    # Dated and dateless historical spellings can map to the same canonical
    # ID. List the dated spelling first so its row/value wins collision
    # resolution against the dateless spelling.
    (
        "fireworks/deepseek-ai/DeepSeek-V4-Pro-0813",
        "deepseek-ai/DeepSeek-V4-Pro-0813",
    ),
    (
        "fireworks/deepseek-ai/DeepSeek-V4-Flash-0731",
        "deepseek-ai/DeepSeek-V4-Flash-0731",
    ),
    (
        "fireworks/deepseek-ai/DeepSeek-V4-Pro",
        "deepseek-ai/DeepSeek-V4-Pro-0813",
    ),
    (
        "fireworks/deepseek-ai/DeepSeek-V4-Flash",
        "deepseek-ai/DeepSeek-V4-Flash-0731",
    ),
    ("fireworks/moonshotai/Kimi-K3", "moonshotai/Kimi-K3"),
    ("fireworks/zai-org/GLM-5.2", "zai-org/GLM-5.2"),
)

# Canonical IDs executed by Fireworks. Their owner namespace is not the
# provider, so the split_part backfill fallback would misclassify any row
# already holding the canonical spelling.
_FIREWORKS_MODEL_IDS = tuple(dict.fromkeys(new_id for _, new_id in _MODEL_ID_RENAMES))

# Model-ID columns under a uniqueness constraint. Renames here must be
# interleaved with collision deletes, one rename at a time, because two
# historical spellings can rename onto the same canonical ID.
_UNIQUE_MODEL_ID_COLUMNS = (
    ("routing_model_catalog_entries", "id"),
    ("model_router_enabled_models", "model_id"),
)

_PLAIN_MODEL_ID_COLUMNS = (
    ("eval_scores", "model_id"),
    ("cost_events", "model"),
    ("routing_prefix_entries", "model"),
    ("routing_prefix_entries", "next_model"),
    ("routing_prefix_entries", "pending_lease_model"),
    ("routing_requests", "selected_model"),
    ("routing_requests", "selector_model"),
    ("routing_requests", "selector_previous_model"),
)

_JSON_MODEL_ID_COLUMNS = (
    ("router_templates", "config_json"),
    ("model_routers", "custom_config_json"),
    ("model_routers", "model_thinking_levels"),
    ("model_routers", "model_output_token_overrides"),
    ("routing_requests", "request_metadata"),
    ("routing_requests", "selector_candidate_models"),
    ("routing_requests", "selector_evals"),
    ("routing_requests", "selector_cost_estimates"),
    ("routing_requests", "decision_details"),
    ("routing_requests", "metadata_json"),
)


def _sql_literal(value: str) -> str:
    return "'" + value.replace("'", "''") + "'"


def _rename_text_column(
    table: str, column: str, renames: tuple[tuple[str, str], ...]
) -> None:
    cases = " ".join(
        f"WHEN {_sql_literal(old_id)} THEN {_sql_literal(new_id)}"
        for old_id, new_id in renames
    )
    old_ids = ", ".join(_sql_literal(old_id) for old_id, _ in renames)
    op.execute(
        sa.text(
            f"UPDATE {table} SET {column} = CASE {column} {cases} END "
            f"WHERE {column} IN ({old_ids})"
        )
    )


def _install_json_renamer(renames: tuple[tuple[str, str], ...]) -> None:
    key_cases = " ".join(
        f"WHEN {_sql_literal(old_id)} THEN {_sql_literal(new_id)}"
        for old_id, new_id in renames
    )
    source_priorities = " ".join(
        f"WHEN {_sql_literal(old_id)} THEN {priority}"
        for priority, (old_id, _) in enumerate(renames, start=1)
    )
    op.execute(
        sa.text(
            f"""
CREATE OR REPLACE FUNCTION pg_temp.dari_rename_model_ids(document jsonb)
RETURNS jsonb
LANGUAGE plpgsql
AS $$
DECLARE
    result jsonb;
    item record;
    mapped_key text;
BEGIN
    CASE jsonb_typeof(document)
        WHEN 'object' THEN
            result := '{{}}'::jsonb;
            FOR item IN
                SELECT key, value
                FROM jsonb_each(document)
                ORDER BY CASE key {source_priorities} ELSE 0 END
            LOOP
                mapped_key := CASE item.key {key_cases} ELSE item.key END;
                IF NOT result ? mapped_key THEN
                    result := result || jsonb_build_object(
                        mapped_key,
                        pg_temp.dari_rename_model_ids(item.value)
                    );
                END IF;
            END LOOP;
            RETURN result;
        WHEN 'array' THEN
            SELECT COALESCE(
                jsonb_agg(
                    pg_temp.dari_rename_model_ids(element)
                    ORDER BY ordinal
                ),
                '[]'::jsonb
            )
            INTO result
            FROM jsonb_array_elements(document) WITH ORDINALITY AS items(element, ordinal);
            RETURN result;
        WHEN 'string' THEN
            RETURN to_jsonb(
                CASE document #>> '{{}}'
                    {key_cases}
                    ELSE document #>> '{{}}'
                END
            );
        ELSE
            RETURN document;
    END CASE;
END;
$$
"""
        )
    )


def _rename_json_column(table: str, column: str) -> None:
    op.execute(
        sa.text(
            f"UPDATE {table} "
            f"SET {column} = pg_temp.dari_rename_model_ids({column}) "
            f"WHERE {column} IS NOT NULL"
        )
    )


def _delete_colliding_model_rows(old_id: str, new_id: str) -> None:
    old = _sql_literal(old_id)
    new = _sql_literal(new_id)
    op.execute(
        sa.text(
            "UPDATE model_router_enabled_models AS new_row "
            "SET fast_mode = new_row.fast_mode OR old_row.fast_mode "
            "FROM model_router_enabled_models AS old_row "
            "WHERE old_row.router_id = new_row.router_id "
            "AND old_row.provider = new_row.provider "
            f"AND old_row.model_id = {old} AND new_row.model_id = {new}"
        )
    )
    op.execute(
        sa.text(
            "DELETE FROM model_router_enabled_models AS old_row "
            f"WHERE old_row.model_id = {old} AND EXISTS ("
            "SELECT 1 FROM model_router_enabled_models AS new_row "
            "WHERE new_row.router_id = old_row.router_id "
            f"AND new_row.model_id = {new})"
        )
    )
    op.execute(
        sa.text(
            "DELETE FROM routing_model_catalog_entries AS old_row "
            f"WHERE old_row.id = {old} AND EXISTS ("
            "SELECT 1 FROM routing_model_catalog_entries AS new_row "
            "WHERE new_row.organization_id IS NOT DISTINCT FROM old_row.organization_id "
            f"AND new_row.id = {new})"
        )
    )


def _backfill_provider_column(table: str, model_column: str) -> None:
    fireworks_ids = ", ".join(
        _sql_literal(model_id) for model_id in _FIREWORKS_MODEL_IDS
    )
    op.execute(
        sa.text(
            f"UPDATE {table} SET provider = CASE "
            f"WHEN {model_column} IN ({fireworks_ids}) THEN 'fireworks' "
            f"ELSE split_part({model_column}, '/', 1) END "
            "WHERE provider IS NULL"
        )
    )


def _backfill_template_provider_bindings() -> None:
    for model_id in _FIREWORKS_MODEL_IDS:
        model = _sql_literal(model_id)
        op.execute(
            sa.text(
                "UPDATE router_templates "
                "SET config_json = jsonb_set("
                "config_json, '{model_providers}', "
                "COALESCE(config_json->'model_providers', '{}'::jsonb) "
                f"|| jsonb_build_object({model}, 'fireworks'), true) "
                "WHERE config_json->'enabled_models' "
                f"@> jsonb_build_array({model}) "
                "AND NOT (COALESCE(config_json->'model_providers', '{}'::jsonb) "
                f"? {model})"
            )
        )


def _rename_model_ids(
    text_columns: tuple[tuple[str, str], ...],
    renames: tuple[tuple[str, str], ...],
) -> None:
    for table, column in text_columns:
        _rename_text_column(table, column, renames)
    _install_json_renamer(renames)
    for table, column in _JSON_MODEL_ID_COLUMNS:
        _rename_json_column(table, column)


def upgrade() -> None:
    """Apply the migration."""
    op.add_column(
        "routing_prefix_entries",
        sa.Column("provider", sa.Text(), nullable=True),
    )
    _backfill_provider_column("routing_prefix_entries", "model")
    op.add_column(
        "model_router_enabled_models",
        sa.Column("provider", sa.Text(), nullable=True),
    )
    _backfill_provider_column("model_router_enabled_models", "model_id")
    op.alter_column("model_router_enabled_models", "provider", nullable=False)
    for old_id, new_id in _MODEL_ID_RENAMES:
        _delete_colliding_model_rows(old_id, new_id)
        for table, column in _UNIQUE_MODEL_ID_COLUMNS:
            _rename_text_column(table, column, ((old_id, new_id),))
    _rename_model_ids(_PLAIN_MODEL_ID_COLUMNS, _MODEL_ID_RENAMES)
    _backfill_template_provider_bindings()
    # native_model_id becomes required: stamp legacy rows with the short name
    # the runtime used to derive (id without its owner-namespace prefix), so
    # every catalog row states its provider-native id explicitly.
    op.execute(
        sa.text(
            "UPDATE routing_model_catalog_entries "
            "SET native_model_id = CASE "
            "WHEN position('/' in id) > 0 THEN substr(id, position('/' in id) + 1) "
            "ELSE id END "
            "WHERE native_model_id IS NULL"
        )
    )


def downgrade() -> None:
    """Revert the migration, best effort.

    Rows merged or deleted by the upgrade's collision handling are not
    restored, canonical IDs with several historical spellings map back to the
    dated spelling only, and template provider bindings and backfilled native
    model ids added by the upgrade are kept.
    """
    reversals: dict[str, str] = {}
    for old_id, new_id in _MODEL_ID_RENAMES:
        reversals.setdefault(new_id, old_id)
    _rename_model_ids(
        _UNIQUE_MODEL_ID_COLUMNS + _PLAIN_MODEL_ID_COLUMNS,
        tuple(reversals.items()),
    )
    op.drop_column("routing_prefix_entries", "provider")
    op.drop_column("model_router_enabled_models", "provider")

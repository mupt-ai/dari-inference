"""add public benchmark model aliases"""

from uuid import uuid4

from alembic import op
import sqlalchemy as sa

revision = "4ca9550feec8"
down_revision = "a3f4c9d8e7b1"
branch_labels = None
depends_on = None

# Seed data mirrors the reviewed model_aliases.py constants this table replaces:
# (source_id, eval_id or None for source-wide, dari_model_slug, ordered labels).
_SEED_ALIASES: tuple[tuple[str, str | None, str, tuple[str, ...]], ...] = (
    # Artificial Analysis — source-wide.
    ("artificial_analysis", None, "openai/gpt-5.5-pro", ("gpt-5-5-pro",)),
    (
        "artificial_analysis",
        None,
        "openai/gpt-5.5",
        (
            "gpt-5-5",
            "gpt-5-5-high",
            "gpt-5-5-medium",
            "gpt-5-5-low",
            "gpt-5-5-non-reasoning",
        ),
    ),
    ("artificial_analysis", None, "openai/gpt-4.1-mini", ("gpt-4-1-mini",)),
    ("artificial_analysis", None, "openai/o3", ("o3",)),
    ("artificial_analysis", None, "openai/o4-mini", ("o4-mini-high", "o4-mini")),
    (
        "artificial_analysis",
        None,
        "openai/gpt-5.4-mini",
        ("gpt-5-4-mini", "gpt-5-4-mini-medium", "gpt-5-4-mini-non-reasoning"),
    ),
    (
        "artificial_analysis",
        None,
        "openai/gpt-5.4-nano",
        ("gpt-5-4-nano", "gpt-5-4-nano-medium", "gpt-5-4-nano-non-reasoning"),
    ),
    ("artificial_analysis", None, "anthropic/claude-fable-5", ("claude-fable-5",)),
    ("artificial_analysis", None, "anthropic/claude-opus-4-8", ("claude-opus-4-8",)),
    (
        "artificial_analysis",
        None,
        "anthropic/claude-sonnet-4-6",
        (
            "claude-sonnet-4-6-adaptive",
            "claude-sonnet-4-6",
            "claude-sonnet-4-6-non-reasoning-low-effort",
        ),
    ),
    (
        "artificial_analysis",
        None,
        "anthropic/claude-haiku-4-5",
        ("claude-4-5-haiku-reasoning", "claude-4-5-haiku"),
    ),
    (
        "artificial_analysis",
        None,
        "fireworks/deepseek-ai/DeepSeek-V4-Pro",
        ("deepseek-v4-pro", "deepseek-v4-pro-high", "deepseek-v4-pro-non-reasoning"),
    ),
    # Scale AI — per-benchmark. SWE-Bench Pro Private is deliberately unmapped.
    ("scale_ai", "evl_public_hil", "openai/gpt-5.5", ("GPT-5.5",)),
    ("scale_ai", "evl_public_hil", "anthropic/claude-opus-4-8", ("Claude Opus 4.8",)),
    ("scale_ai", "evl_public_mcp_atlas", "openai/gpt-5.5", ("gpt-5.5 (xhigh)",)),
    (
        "scale_ai",
        "evl_public_mcp_atlas",
        "openai/gpt-5.4-mini",
        ("gpt-5.4-mini (xhigh)",),
    ),
    (
        "scale_ai",
        "evl_public_mcp_atlas",
        "anthropic/claude-opus-4-8",
        ("claude-opus-4-8 (max)",),
    ),
    (
        "scale_ai",
        "evl_public_mcp_atlas",
        "anthropic/claude-sonnet-4-6",
        ("claude-sonnet-4-6",),
    ),
    (
        "scale_ai",
        "evl_public_mcp_atlas",
        "anthropic/claude-haiku-4-5",
        ("claude-haiku-4-5",),
    ),
    (
        "scale_ai",
        "evl_public_swe_bench_pro_public",
        "anthropic/claude-haiku-4-5",
        ("claude-4-5-haiku",),
    ),
    (
        "scale_ai",
        "evl_public_swe_atlas_qna",
        "openai/gpt-5.5",
        ("GPT 5.5 (Codex) xHigh",),
    ),
    (
        "scale_ai",
        "evl_public_swe_atlas_qna",
        "anthropic/claude-opus-4-8",
        ("Opus 4.8 (Claude Code)",),
    ),
    (
        "scale_ai",
        "evl_public_swe_atlas_qna",
        "anthropic/claude-sonnet-4-6",
        ("Sonnet 4.6 (Claude Code)",),
    ),
    (
        "scale_ai",
        "evl_public_swe_atlas_refactoring",
        "openai/gpt-5.5",
        ("GPT-5.5 (Codex) xHigh",),
    ),
    (
        "scale_ai",
        "evl_public_swe_atlas_refactoring",
        "anthropic/claude-opus-4-8",
        ("Opus 4.8 (Claude Code)",),
    ),
    (
        "scale_ai",
        "evl_public_swe_atlas_refactoring",
        "anthropic/claude-sonnet-4-6",
        ("Sonnet-4.6 (Claude Code)",),
    ),
    (
        "scale_ai",
        "evl_public_swe_atlas_tw",
        "openai/gpt-5.5",
        ("GPT-5.5 (Codex) xHigh",),
    ),
    (
        "scale_ai",
        "evl_public_swe_atlas_tw",
        "anthropic/claude-opus-4-8",
        ("Opus 4.8 (Claude Code)",),
    ),
    (
        "scale_ai",
        "evl_public_swe_atlas_tw",
        "anthropic/claude-sonnet-4-6",
        ("Sonnet-4.6 (Claude Code)",),
    ),
    # Vals AI — source-wide.
    ("vals_ai", None, "openai/gpt-5.5", ("openai/gpt-5.5", "openai/gpt-5.5-high")),
    (
        "vals_ai",
        None,
        "openai/gpt-4.1-mini",
        ("openai/gpt-4.1-mini", "openai/gpt-4.1-mini-2025-04-14"),
    ),
    ("vals_ai", None, "openai/o3", ("openai/o3", "openai/o3-2025-04-16")),
    (
        "vals_ai",
        None,
        "openai/o4-mini",
        ("openai/o4-mini", "openai/o4-mini-2025-04-16"),
    ),
    (
        "vals_ai",
        None,
        "openai/gpt-5.4-mini",
        ("openai/gpt-5.4-mini", "openai/gpt-5.4-mini-2026-03-17"),
    ),
    (
        "vals_ai",
        None,
        "openai/gpt-5.4-nano",
        ("openai/gpt-5.4-nano", "openai/gpt-5.4-nano-2026-03-17"),
    ),
    ("vals_ai", None, "anthropic/claude-fable-5", ("anthropic/claude-fable-5",)),
    ("vals_ai", None, "anthropic/claude-opus-4-8", ("anthropic/claude-opus-4-8",)),
    ("vals_ai", None, "anthropic/claude-sonnet-4-6", ("anthropic/claude-sonnet-4-6",)),
    (
        "vals_ai",
        None,
        "anthropic/claude-haiku-4-5",
        (
            "anthropic/claude-haiku-4-5",
            "anthropic/claude-haiku-4-5-20251001",
            "anthropic/claude-haiku-4-5-20251001-thinking",
        ),
    ),
    (
        "vals_ai",
        None,
        "fireworks/deepseek-ai/DeepSeek-V4-Pro",
        ("deepseek/deepseek-v4-pro",),
    ),
)


def upgrade() -> None:
    """Apply the migration."""
    _upsert_claude_fable_model()
    table = op.create_table(
        "public_benchmark_model_aliases",
        sa.Column("id", sa.Text(), nullable=False),
        sa.Column("source_id", sa.Text(), nullable=False),
        sa.Column("eval_id", sa.Text(), nullable=True),
        sa.Column("upstream_label", sa.Text(), nullable=False),
        sa.Column("dari_model_slug", sa.Text(), nullable=False),
        sa.Column("priority", sa.Integer(), nullable=False),
        sa.Column("notes", sa.Text(), nullable=True),
        sa.Column("created_by_user_id", sa.Text(), nullable=True),
        sa.Column("updated_by_user_id", sa.Text(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "source_id in ('artificial_analysis', 'scale_ai', 'vals_ai')",
            name="ck_public_benchmark_model_aliases_source_id_values",
        ),
        sa.CheckConstraint(
            "priority >= 0",
            name="ck_public_benchmark_model_aliases_priority_nonnegative",
        ),
        sa.CheckConstraint(
            "source_id != 'scale_ai' OR eval_id IS NOT NULL",
            name="ck_public_benchmark_model_aliases_scale_requires_eval_id",
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_public_benchmark_model_aliases_source_slug_priority",
        "public_benchmark_model_aliases",
        ["source_id", "dari_model_slug", "priority"],
        unique=False,
    )
    op.create_index(
        "uq_public_benchmark_model_aliases_source_eval_label",
        "public_benchmark_model_aliases",
        ["source_id", "eval_id", "upstream_label"],
        unique=True,
        postgresql_where=sa.text("eval_id is not null"),
        sqlite_where=sa.text("eval_id is not null"),
    )
    op.create_index(
        "uq_public_benchmark_model_aliases_source_label",
        "public_benchmark_model_aliases",
        ["source_id", "upstream_label"],
        unique=True,
        postgresql_where=sa.text("eval_id is null"),
        sqlite_where=sa.text("eval_id is null"),
    )

    op.bulk_insert(
        table,
        [
            {
                "id": f"pba_{uuid4().hex}",
                "source_id": source_id,
                "eval_id": eval_id,
                "upstream_label": label,
                "dari_model_slug": slug,
                "priority": priority,
                "notes": None,
                "created_by_user_id": None,
                "updated_by_user_id": None,
            }
            for source_id, eval_id, slug, labels in _SEED_ALIASES
            for priority, label in enumerate(labels)
        ],
    )


def downgrade() -> None:
    """Revert the migration."""
    op.drop_index(
        "uq_public_benchmark_model_aliases_source_label",
        table_name="public_benchmark_model_aliases",
        postgresql_where=sa.text("eval_id is null"),
        sqlite_where=sa.text("eval_id is null"),
    )
    op.drop_index(
        "uq_public_benchmark_model_aliases_source_eval_label",
        table_name="public_benchmark_model_aliases",
        postgresql_where=sa.text("eval_id is not null"),
        sqlite_where=sa.text("eval_id is not null"),
    )
    op.drop_index(
        "ix_public_benchmark_model_aliases_source_slug_priority",
        table_name="public_benchmark_model_aliases",
    )
    op.drop_table("public_benchmark_model_aliases")
    op.execute(
        """
        DELETE FROM routing_model_catalog_entries
        WHERE id = 'anthropic/claude-fable-5'
            AND organization_id IS NULL
        """
    )


def _upsert_claude_fable_model() -> None:
    op.execute(
        """
        INSERT INTO routing_model_catalog_entries (
            catalog_entry_id,
            id,
            organization_id,
            provider,
            provider_label,
            display_name,
            native_model_id,
            base_url,
            credential_id,
            api,
            context_window,
            supports_managed_key,
            input_cost_per_mtok,
            output_cost_per_mtok,
            cached_input_cost_per_mtok,
            cache_write_cost_per_mtok
        )
        VALUES (
            'anthropic/claude-fable-5',
            'anthropic/claude-fable-5',
            NULL,
            'anthropic',
            'Anthropic',
            'claude-fable-5',
            NULL,
            NULL,
            NULL,
            NULL,
            1000000,
            true,
            10,
            50,
            1,
            12.5
        )
        ON CONFLICT (id) WHERE organization_id IS NULL DO UPDATE SET
            provider = EXCLUDED.provider,
            provider_label = EXCLUDED.provider_label,
            display_name = EXCLUDED.display_name,
            native_model_id = EXCLUDED.native_model_id,
            base_url = EXCLUDED.base_url,
            api = EXCLUDED.api,
            context_window = EXCLUDED.context_window,
            supports_managed_key = EXCLUDED.supports_managed_key,
            input_cost_per_mtok = EXCLUDED.input_cost_per_mtok,
            output_cost_per_mtok = EXCLUDED.output_cost_per_mtok,
            cached_input_cost_per_mtok = EXCLUDED.cached_input_cost_per_mtok,
            cache_write_cost_per_mtok = EXCLUDED.cache_write_cost_per_mtok,
            updated_at = now()
        """
    )

"""unify session event ledger

Revision ID: 7bd2e4c9a101
Revises: f27b1d0a9c3e
Create Date: 2026-05-06 00:00:00.000000
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "7bd2e4c9a101"
down_revision = "f27b1d0a9c3e"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("session_events", sa.Column("id", sa.Text(), nullable=True))
    op.add_column("session_events", sa.Column("source", sa.Text(), nullable=True))
    op.add_column("session_events", sa.Column("actor_type", sa.Text(), nullable=True))
    op.add_column("session_events", sa.Column("actor_id", sa.Text(), nullable=True))
    op.add_column("session_events", sa.Column("dedup_key", sa.Text(), nullable=True))

    op.execute(
        "UPDATE session_events SET id = session_id || chr(58) || 'evt_' || sequence_number"
    )
    op.execute(
        """
        UPDATE session_events
        SET data = jsonb_strip_nulls(
                (data::jsonb - 'status')
                || jsonb_build_object(
                    'to', COALESCE(
                        data ->> 'status',
                        CASE event_type
                            WHEN 'message.completed' THEN 'completed'
                            WHEN 'message.failed' THEN 'failed'
                            ELSE NULL
                        END
                    )
                )
            )::json,
            event_type = 'message.status_changed'
        WHERE event_type IN ('message.status', 'message.completed', 'message.failed')
        """
    )
    op.execute(
        """
        UPDATE session_events
        SET data = jsonb_strip_nulls(
                data::jsonb
                || jsonb_build_object(
                    'to', replace(event_type, 'session.status_', '')
                )
            )::json,
            event_type = 'session.status_changed'
        WHERE event_type IN (
            'session.status_running',
            'session.status_idle',
            'session.status_terminated'
        )
        """
    )
    op.execute(
        """
        UPDATE session_events
        SET data = jsonb_build_object(
                'content', COALESCE(data #> '{message,content}', '[]'::jsonb)
            )::json,
            event_type = 'assistant.message_completed'
        WHERE event_type = 'pi.message_end'
          AND data #>> '{message,role}' = 'assistant'
        """
    )
    op.execute(
        """
        UPDATE session_events
        SET data = jsonb_build_object(
                'tool_call_id', data #>> '{message,toolCallId}',
                'tool_name', data #>> '{message,toolName}',
                'result', data -> 'message',
                'is_error', COALESCE((data #>> '{message,isError}')::boolean, false)
            )::json,
            event_type = CASE
                WHEN COALESCE((data #>> '{message,isError}')::boolean, false)
                    THEN 'tool.call_failed'
                ELSE 'tool.call_completed'
            END
        WHERE event_type = 'pi.message_end'
          AND data #>> '{message,role}' = 'toolResult'
        """
    )
    op.execute(
        """
        UPDATE session_events
        SET data = jsonb_build_object(
                'tool_call_id', data ->> 'toolCallId',
                'tool_name', data ->> 'toolName',
                'result', data -> 'result',
                'is_error', COALESCE((data ->> 'isError')::boolean, false)
            )::json,
            event_type = CASE
                WHEN COALESCE((data ->> 'isError')::boolean, false)
                    THEN 'tool.call_failed'
                ELSE 'tool.call_completed'
            END
        WHERE event_type = 'pi.tool_execution_end'
        """
    )
    op.execute(
        """
        UPDATE session_events
        SET data = jsonb_build_object(
                'content', (
                    SELECT message -> 'content'
                    FROM jsonb_array_elements(data::jsonb -> 'messages')
                        WITH ORDINALITY AS agent_message(message, ordinal)
                    WHERE message ->> 'role' = 'assistant'
                      AND jsonb_typeof(message -> 'content') = 'array'
                    ORDER BY ordinal DESC
                    LIMIT 1
                )
            )::json,
            event_type = 'assistant.message_completed'
        WHERE event_type = 'pi.agent_end'
          AND EXISTS (
              SELECT 1
              FROM jsonb_array_elements(data::jsonb -> 'messages') AS agent_message(message)
              WHERE message ->> 'role' = 'assistant'
                AND jsonb_typeof(message -> 'content') = 'array'
          )
        """
    )
    op.execute("DELETE FROM session_events WHERE event_type = 'pi.agent_end'")
    op.execute(
        """
        UPDATE session_events
        SET event_type = CASE
            WHEN event_type = 'tool.result' THEN 'tool.result_submitted'
            WHEN event_type = 'tool.call_timed_out' THEN 'tool.call_failed'
            ELSE event_type
        END
        WHERE event_type IN ('tool.result', 'tool.call_timed_out')
        """
    )
    op.execute(
        """
        UPDATE session_events
        SET data = (data::jsonb || '{"is_error": true, "reason": "timeout"}'::jsonb)::json
        WHERE event_type = 'tool.call_failed'
          AND data ->> 'reason' IS NULL
          AND data ->> 'error' ILIKE '%timed out%'
        """
    )
    op.execute(
        """
        UPDATE session_events
        SET source = CASE
            WHEN event_type = 'user.message' THEN 'user'
            WHEN event_type = 'tool.result_submitted' THEN 'webhook'
            WHEN event_type LIKE 'pi.%' THEN 'pi'
            WHEN event_type LIKE 'webhook.%' THEN 'webhook'
            ELSE 'platform'
        END,
        actor_type = CASE
            WHEN event_type = 'user.message' THEN 'user'
            WHEN event_type = 'assistant.message_completed' THEN 'assistant'
            WHEN event_type LIKE 'tool.call_%' THEN 'tool'
            WHEN event_type = 'tool.result_submitted' THEN 'webhook'
            WHEN event_type LIKE 'pi.%' THEN 'runtime'
            WHEN event_type LIKE 'webhook.%' THEN 'webhook'
            ELSE 'system'
        END
        """
    )
    op.execute(
        """
        UPDATE session_events
        SET dedup_key = CASE
            WHEN event_type = 'tool.call_requested' AND data ? 'tool_call_id'
                THEN 'tool.call_requested' || chr(58) || COALESCE(message_id, '') || chr(58) || (data ->> 'tool_call_id')
            WHEN event_type = 'tool.result_submitted' AND data ? 'tool_call_id'
                THEN 'tool.result_submitted' || chr(58) || COALESCE(message_id, '') || chr(58) || (data ->> 'tool_call_id')
            WHEN event_type IN (
                    'tool.call_started',
                    'tool.call_completed',
                    'tool.call_failed'
                ) AND data ? 'tool_call_id'
                THEN event_type || chr(58) || COALESCE(message_id, '') || chr(58) || (data ->> 'tool_call_id')
            WHEN event_type = 'assistant.message_completed'
                THEN 'assistant.message_completed' || chr(58) || session_id || chr(58) || COALESCE(message_id, '') || chr(58) || encode(sha256(convert_to((data::jsonb)::text, 'UTF8')), 'hex')
            ELSE NULL
        END
        """
    )
    op.execute(
        """
        DELETE FROM session_events
        WHERE id IN (
            SELECT id
            FROM (
                SELECT
                    id,
                    row_number() OVER (
                        PARTITION BY session_id, dedup_key
                        ORDER BY sequence_number
                    ) AS duplicate_number
                FROM session_events
                WHERE dedup_key IS NOT NULL
            ) duplicate_events
            WHERE duplicate_number > 1
        )
        """
    )

    op.alter_column("session_events", "id", nullable=False)
    op.alter_column("session_events", "source", nullable=False)
    op.alter_column("session_events", "actor_type", nullable=False)

    op.drop_constraint("session_events_pkey", "session_events", type_="primary")
    op.create_primary_key("session_events_pkey", "session_events", ["id"])
    op.create_unique_constraint(
        "uq_session_events_session_id_sequence_number",
        "session_events",
        ["session_id", "sequence_number"],
    )
    op.create_index(
        "ux_session_events_session_id_dedup_key",
        "session_events",
        ["session_id", "dedup_key"],
        unique=True,
        postgresql_where=sa.text("dedup_key IS NOT NULL"),
    )

    op.drop_table("message_events")


def downgrade() -> None:
    op.create_table(
        "message_events",
        sa.Column("message_id", sa.Text(), nullable=False),
        sa.Column("sequence_number", sa.Integer(), nullable=False),
        sa.Column("session_id", sa.Text(), nullable=False),
        sa.Column("event_type", sa.Text(), nullable=False),
        sa.Column("data", sa.JSON(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "sequence_number >= 1",
            name="ck_message_events_sequence_number_positive",
        ),
        sa.ForeignKeyConstraint(
            ["message_id"],
            ["messages.id"],
            name="fk_message_events_message_id_messages",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["session_id"],
            ["sessions.id"],
            name="fk_message_events_session_id_sessions",
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("message_id", "sequence_number"),
    )
    op.create_index("ix_message_events_session_id", "message_events", ["session_id"])

    op.drop_index("ux_session_events_session_id_dedup_key", table_name="session_events")
    op.drop_constraint(
        "uq_session_events_session_id_sequence_number",
        "session_events",
        type_="unique",
    )
    op.drop_constraint("session_events_pkey", "session_events", type_="primary")
    op.create_primary_key(
        "session_events_pkey",
        "session_events",
        ["session_id", "sequence_number"],
    )
    op.drop_column("session_events", "dedup_key")
    op.drop_column("session_events", "actor_id")
    op.drop_column("session_events", "actor_type")
    op.drop_column("session_events", "source")
    op.drop_column("session_events", "id")

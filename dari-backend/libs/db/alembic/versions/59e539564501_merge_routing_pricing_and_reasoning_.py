"""merge routing pricing and reasoning heads

Revision ID: 59e539564501
Revises: 451c145aaa05, a8aecb95fca5
Create Date: 2026-07-07 00:00:00.000000
"""

from __future__ import annotations

revision = "59e539564501"
down_revision = ("451c145aaa05", "a8aecb95fca5")
branch_labels = None
depends_on = None


def upgrade() -> None:
    """Apply the migration."""


def downgrade() -> None:
    """Revert the migration."""

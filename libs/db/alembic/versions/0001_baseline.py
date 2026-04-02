"""Baseline migration."""

from __future__ import annotations

from collections.abc import Sequence

revision: str = "0001_baseline"
down_revision: str | None = None
branch_labels: Sequence[str] | None = None
depends_on: Sequence[str] | None = None


def upgrade() -> None:
    """Apply the baseline migration."""
    pass


def downgrade() -> None:
    """Revert the baseline migration."""
    pass

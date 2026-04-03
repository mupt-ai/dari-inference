import os
import subprocess
import sys
from pathlib import Path


REPO_ROOT = Path(__file__).resolve().parents[2]


def render_upgrade_sql() -> str:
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
            "upgrade",
            "head",
            "--sql",
        ],
        capture_output=True,
        check=True,
        cwd=REPO_ROOT,
        env=env,
        text=True,
    )
    return result.stdout


def test_migration_sql_adds_deferred_foreign_keys_and_source_snapshots() -> None:
    sql = render_upgrade_sql()

    assert (
        "ALTER TABLE agents ADD CONSTRAINT fk_agents_active_version_id_versions" in sql
    )
    assert (
        "ALTER TABLE sessions ADD CONSTRAINT fk_sessions_last_message_id_messages"
        in sql
    )
    assert "CREATE TABLE source_snapshots" in sql
    assert "ALTER TABLE versions ADD COLUMN source_snapshot_id TEXT" in sql
    assert (
        "ALTER TABLE versions ADD CONSTRAINT "
        "fk_versions_source_snapshot_id_source_snapshots"
    ) in sql

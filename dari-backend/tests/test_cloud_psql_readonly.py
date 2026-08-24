from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path

import pytest


SCRIPT = Path(__file__).parents[1] / "scripts" / "cloud_psql_readonly.sh"


def _write_executable(path: Path, content: str) -> None:
    path.write_text(content)
    path.chmod(0o755)


def _run_psql_reader(
    tmp_path: Path,
    *,
    environment: str,
    private_ip: str,
    local_port: int = 55432,
) -> tuple[subprocess.CompletedProcess[str], str, str]:
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    script = tmp_path / SCRIPT.name
    shutil.copy2(SCRIPT, script)

    gcloud_calls_path = tmp_path / "gcloud-calls.txt"
    nc_count_path = tmp_path / "nc-count.txt"
    psql_invocation_path = tmp_path / "psql-invocation.txt"

    _write_executable(
        bin_dir / "gcloud",
        """#!/usr/bin/env bash
set -euo pipefail
printf '%s\n' "$*" >>"${FAKE_GCLOUD_CALLS_PATH}"
case "$1 $2" in
  "auth list")
    printf '%s\n' "reader@mupt.ai"
    ;;
  "sql instances")
    printf 'PRIVATE,%s\n' "${FAKE_PRIVATE_IP}"
    ;;
  "compute ssh")
    exec tail -f /dev/null
    ;;
  "sql generate-login-token")
    printf '%s\n' "short-lived-token"
    ;;
  *)
    printf 'Unexpected gcloud invocation: %s\n' "$*" >&2
    exit 1
    ;;
esac
""",
    )
    _write_executable(
        bin_dir / "nc",
        """#!/usr/bin/env bash
set -euo pipefail
count=0
if [[ -f "${FAKE_NC_COUNT_PATH}" ]]; then
  count="$(cat "${FAKE_NC_COUNT_PATH}")"
fi
count=$((count + 1))
printf '%s\n' "${count}" >"${FAKE_NC_COUNT_PATH}"
if [[ "${count}" -eq 1 ]]; then
  exit 1
fi
exit 0
""",
    )
    _write_executable(
        bin_dir / "psql",
        """#!/usr/bin/env bash
set -euo pipefail
{
  printf 'args=%s\n' "$*"
  printf 'PGAPPNAME=%s\n' "${PGAPPNAME}"
  printf 'PGDATABASE=%s\n' "${PGDATABASE}"
  printf 'PGHOST=%s\n' "${PGHOST}"
  printf 'PGOPTIONS=%s\n' "${PGOPTIONS}"
  printf 'PGPORT=%s\n' "${PGPORT}"
  printf 'PGSSLMODE=%s\n' "${PGSSLMODE}"
  printf 'PGUSER=%s\n' "${PGUSER}"
  printf 'PSQL_HISTORY=%s\n' "${PSQL_HISTORY}"
} >"${FAKE_PSQL_INVOCATION_PATH}"
""",
    )

    env = os.environ.copy()
    env.update(
        {
            "DARI_DB_LOCAL_PORT": str(local_port),
            "FAKE_GCLOUD_CALLS_PATH": str(gcloud_calls_path),
            "FAKE_NC_COUNT_PATH": str(nc_count_path),
            "FAKE_PRIVATE_IP": private_ip,
            "FAKE_PSQL_INVOCATION_PATH": str(psql_invocation_path),
            "PATH": f"{bin_dir}:{env['PATH']}",
        }
    )
    result = subprocess.run(
        ["bash", str(script), environment, "--command", "SELECT 1"],
        capture_output=True,
        check=False,
        env=env,
        text=True,
        timeout=10,
    )
    return (
        result,
        gcloud_calls_path.read_text(),
        psql_invocation_path.read_text() if psql_invocation_path.exists() else "",
    )


@pytest.mark.parametrize(
    ("environment", "project_id", "private_ip", "local_port"),
    [
        ("dev", "dari-agent-host-dev", "10.17.0.3", 55432),
        ("prod", "dari-agent-host-prod", "172.22.0.3", 55433),
    ],
)
def test_psql_reader_uses_selected_environment(
    tmp_path: Path,
    environment: str,
    project_id: str,
    private_ip: str,
    local_port: int,
) -> None:
    result, gcloud_calls, psql_invocation = _run_psql_reader(
        tmp_path,
        environment=environment,
        private_ip=private_ip,
        local_port=local_port,
    )

    assert result.returncode == 0, result.stderr
    assert f"Opening read-only {environment} agent_host diagnostics" in result.stderr
    assert "sql instances describe agent-host-postgres" in gcloud_calls
    assert f"--project={project_id}" in gcloud_calls
    assert "compute ssh agent-host-db-bastion" in gcloud_calls
    assert "--zone=us-central1-a" in gcloud_calls
    assert "--tunnel-through-iap" in gcloud_calls
    assert f"-L 127.0.0.1:{local_port}:{private_ip}:5432" in gcloud_calls
    assert "sql generate-login-token" in gcloud_calls
    assert (
        "args=--no-psqlrc --set=ON_ERROR_STOP=on --command SELECT 1" in psql_invocation
    )
    assert f"PGAPPNAME=dari-{environment}-human-diagnostics" in psql_invocation
    assert "PGDATABASE=agent_host" in psql_invocation
    assert "PGHOST=127.0.0.1" in psql_invocation
    assert "default_transaction_read_only=on" in psql_invocation
    assert f"PGPORT={local_port}" in psql_invocation
    assert "PGSSLMODE=require" in psql_invocation
    assert "PGUSER=reader@mupt.ai" in psql_invocation
    assert "PSQL_HISTORY=/dev/null" in psql_invocation


def test_psql_reader_rejects_unknown_environment_before_running_commands() -> None:
    result = subprocess.run(
        ["bash", str(SCRIPT), "staging"],
        capture_output=True,
        check=False,
        text=True,
    )

    assert result.returncode == 2
    assert "ENVIRONMENT" in result.stderr


def test_psql_reader_help_does_not_start_a_connection() -> None:
    result = subprocess.run(
        ["bash", str(SCRIPT), "--help"],
        capture_output=True,
        check=False,
        text=True,
    )

    assert result.returncode == 0
    assert "cloud_psql_readonly.sh ENVIRONMENT" in result.stderr

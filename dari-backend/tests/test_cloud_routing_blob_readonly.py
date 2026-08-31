from __future__ import annotations

import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest


SCRIPT = Path(__file__).parents[1] / "scripts" / "cloud_routing_blob_readonly.sh"
REQUEST_ID = "rreq_0123456789abcdef0123456789abcdef"
ENVIRONMENTS = (
    ("dev", "dari-agent-host-dev-dari-routing-logs"),
    ("prod", "dari-agent-host-prod-dari-routing-logs"),
)


def _run_blob_reader(
    tmp_path: Path,
    *,
    arguments: list[str],
    metadata: dict[str, object] | None,
) -> tuple[subprocess.CompletedProcess[str], str, str | None]:
    scripts_dir = tmp_path / "scripts"
    bin_dir = tmp_path / "bin"
    scripts_dir.mkdir()
    bin_dir.mkdir()

    script = scripts_dir / SCRIPT.name
    shutil.copy2(SCRIPT, script)

    sql_path = tmp_path / "query.sql"
    psql_wrapper = scripts_dir / "cloud_psql_readonly.sh"
    psql_wrapper.write_text(
        "#!/usr/bin/env bash\n"
        "set -euo pipefail\n"
        'printf \'%s\\n\' "$*" >"${FAKE_SQL_PATH}"\n'
        'cat >>"${FAKE_SQL_PATH}"\n'
        "printf '%s\\n' \"${FAKE_DB_RESULT}\"\n"
    )
    psql_wrapper.chmod(0o755)

    gcloud_args_path = tmp_path / "gcloud-args.txt"
    gcloud = bin_dir / "gcloud"
    gcloud.write_text(
        "#!/usr/bin/env bash\n"
        "set -euo pipefail\n"
        'printf \'%s\\n\' "$*" >"${FAKE_GCLOUD_ARGS_PATH}"\n'
        "printf '%s' \"${FAKE_BLOB_BODY}\"\n"
    )
    gcloud.chmod(0o755)

    env = os.environ.copy()
    env.update(
        {
            "FAKE_BLOB_BODY": "retained blob",
            "FAKE_DB_RESULT": "" if metadata is None else json.dumps(metadata),
            "FAKE_GCLOUD_ARGS_PATH": str(gcloud_args_path),
            "FAKE_SQL_PATH": str(sql_path),
            "PATH": f"{bin_dir}:{env['PATH']}",
        }
    )
    result = subprocess.run(
        ["bash", str(script), *arguments],
        capture_output=True,
        check=False,
        env=env,
        text=True,
    )
    return (
        result,
        sql_path.read_text() if sql_path.exists() else "",
        gcloud_args_path.read_text().strip() if gcloud_args_path.exists() else None,
    )


@pytest.mark.parametrize(("environment", "expected_bucket"), ENVIRONMENTS)
@pytest.mark.parametrize(
    ("option", "column", "label", "object_kind"),
    [
        ("--request", "request_blob_key", "request", "client_request"),
        ("--response", "response_blob_key", "response", "client_response"),
        (
            "--selector-prompt",
            "selector_prompt_blob_key",
            "selector prompt",
            "selector_prompt",
        ),
        (
            "--selector-output",
            "selector_output_blob_key",
            "selector output",
            "selector_output",
        ),
    ],
)
def test_blob_reader_streams_each_supported_blob(
    tmp_path: Path,
    environment: str,
    expected_bucket: str,
    option: str,
    column: str,
    label: str,
    object_kind: str,
) -> None:
    blob_key = f"routing/org_test/{REQUEST_ID}/{object_kind}.json"
    result, sql, gcloud_args = _run_blob_reader(
        tmp_path,
        arguments=[environment, REQUEST_ID, option],
        metadata={
            "zdr": False,
            "blob_bucket": expected_bucket,
            "blob_key": blob_key,
            "blob_format": (
                "interaction_request_v1" if option == "--request" else None
            ),
            "source_protocol": "openai_responses",
        },
    )

    assert result.returncode == 0
    assert result.stdout == "retained blob"
    assert f"Streaming {environment} {label} for {REQUEST_ID}" in result.stderr
    assert sql.startswith(f"{environment} --no-align")
    assert column in sql
    assert f"--set=routing_request_id={REQUEST_ID}" in sql
    assert "WHERE id = :'routing_request_id'" in sql
    assert gcloud_args == f"storage cat gs://{expected_bucket}/{blob_key}"


@pytest.mark.parametrize(
    ("metadata", "expected_error"),
    [
        (None, "was not found"),
        (
            {
                "zdr": True,
                "blob_bucket": None,
                "blob_key": None,
                "blob_format": None,
                "source_protocol": "openai_chat",
            },
            "used Zero Data Retention",
        ),
        (
            {
                "zdr": False,
                "blob_bucket": None,
                "blob_key": None,
                "blob_format": None,
                "source_protocol": "anthropic_messages",
            },
            "has no retained response blob",
        ),
        (
            {
                "zdr": False,
                "blob_bucket": "unexpected-bucket",
                "blob_key": "routing/blob.json",
                "blob_format": None,
                "source_protocol": "openai_chat",
            },
            "does not reference the expected prod routing-log bucket",
        ),
        (
            {
                "zdr": False,
                "blob_bucket": "dari-agent-host-prod-dari-routing-logs",
                "blob_key": f"routing/org_test/{REQUEST_ID}/client_response*.json",
                "blob_format": None,
                "source_protocol": "openai_chat",
            },
            "has an invalid response object key",
        ),
    ],
)
def test_blob_reader_fails_closed_before_reading_storage(
    tmp_path: Path,
    metadata: dict[str, object] | None,
    expected_error: str,
) -> None:
    result, _, gcloud_args = _run_blob_reader(
        tmp_path,
        arguments=["prod", REQUEST_ID, "--response"],
        metadata=metadata,
    )

    assert result.returncode == 1
    assert expected_error in result.stderr
    assert gcloud_args is None


def test_blob_reader_rejects_unknown_environment_before_querying(
    tmp_path: Path,
) -> None:
    result, sql, gcloud_args = _run_blob_reader(
        tmp_path,
        arguments=["staging", REQUEST_ID, "--request"],
        metadata=None,
    )

    assert result.returncode == 2
    assert "ENVIRONMENT" in result.stderr
    assert sql == ""
    assert gcloud_args is None


def test_blob_reader_rejects_untrusted_request_id_before_querying(
    tmp_path: Path,
) -> None:
    result, sql, gcloud_args = _run_blob_reader(
        tmp_path,
        arguments=[
            "prod",
            f"{REQUEST_ID}'; DROP TABLE routing_requests; --",
            "--request",
        ],
        metadata=None,
    )

    assert result.returncode == 2
    assert "must have the form rreq_" in result.stderr
    assert sql == ""
    assert gcloud_args is None

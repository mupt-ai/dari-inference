from __future__ import annotations

import pytest

from agent_host.domain.files import build_file_storage_key, normalize_uploaded_filename
from agent_host.domain.source_snapshots import build_source_snapshot_object_key
from agent_host.domain.storage_bindings import (
    build_storage_binding_session_prefix,
    normalize_storage_base_prefix,
    normalize_storage_binding_name,
)


def test_file_domain_helpers_normalize_safe_paths() -> None:
    assert normalize_uploaded_filename(" reports/final.txt ") == "final.txt"
    assert normalize_uploaded_filename(r"windows\path\file.txt") == "file.txt"
    assert build_file_storage_key(" file_123 ") == "files/file_123"

    with pytest.raises(ValueError, match="filename must be provided"):
        normalize_uploaded_filename(None)
    with pytest.raises(ValueError, match="filename must be provided"):
        normalize_uploaded_filename(" ")
    with pytest.raises(ValueError, match="non-empty file name"):
        normalize_uploaded_filename("../")
    with pytest.raises(ValueError, match="file_id must be non-empty"):
        build_file_storage_key(" ")


def test_source_snapshot_object_key_normalizes_inputs() -> None:
    assert build_source_snapshot_object_key(" snap_123 ", " ABCDEF ") == (
        "source-snapshots/snap_123/sha256-abcdef.tar.gz"
    )

    with pytest.raises(ValueError, match="source_snapshot_id"):
        build_source_snapshot_object_key(" ", "abcdef")
    with pytest.raises(ValueError, match="archive_sha256"):
        build_source_snapshot_object_key("snap_123", " ")


def test_storage_binding_domain_helpers_normalize_values() -> None:
    assert normalize_storage_binding_name(" Logs_2026 ") == "logs_2026"
    assert normalize_storage_base_prefix("/ customer / sessions /") == (
        "customer/sessions"
    )
    assert (
        build_storage_binding_session_prefix(
            base_prefix="/customer/data/",
            session_id=" sess_123 ",
        )
        == "customer/data/sessions/sess_123"
    )


@pytest.mark.parametrize(
    ("value", "match"),
    [
        (123, "non-empty string"),
        (" ", "non-empty"),
        ("9bad", "must match"),
        ("bad.name", "must match"),
    ],
)
def test_storage_binding_name_rejects_invalid_values(
    value: object,
    match: str,
) -> None:
    with pytest.raises(ValueError, match=match):
        normalize_storage_binding_name(value)


@pytest.mark.parametrize("value", [123, " ", "a//b", "a/./b", "a/../b"])
def test_storage_base_prefix_rejects_invalid_values(value: object) -> None:
    with pytest.raises(ValueError):
        normalize_storage_base_prefix(value)


def test_storage_session_prefix_rejects_empty_session_id() -> None:
    with pytest.raises(ValueError, match="session_id"):
        build_storage_binding_session_prefix(base_prefix="base", session_id=" ")

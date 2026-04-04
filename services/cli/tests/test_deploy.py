from __future__ import annotations

import io
import json
import shutil
import subprocess
import tarfile

import pytest

from dari_cli.__main__ import main
from dari_cli.deploy import (
    build_source_bundle,
    collect_source_metadata,
    deploy_checkout,
    prepare_deploy_request,
)


def _git_available() -> bool:
    return shutil.which("git") is not None


def test_build_source_bundle_packages_checkout_and_skips_git_metadata(tmp_path) -> None:
    (tmp_path / "dari.yml").write_text(
        "\n".join(
            [
                "name: support-agent",
                "sdk: openai-agents",
                "entrypoint: agent.py:agent",
            ]
        ),
        encoding="utf-8",
    )
    (tmp_path / "agent.py").write_text("agent = object()\n", encoding="utf-8")
    (tmp_path / ".git").mkdir()
    (tmp_path / ".git" / "config").write_text("[core]\n", encoding="utf-8")
    (tmp_path / ".venv").mkdir()
    (tmp_path / ".venv" / "ignore.txt").write_text("ignored\n", encoding="utf-8")

    bundle = build_source_bundle(tmp_path)

    assert bundle.file_count == 2
    assert bundle.size_bytes > 0
    assert bundle.sha256

    with tarfile.open(fileobj=io.BytesIO(bundle.content), mode="r:gz") as archive:
        names = sorted(archive.getnames())

    assert names == ["agent.py", "dari.yml"]


@pytest.mark.skipif(not _git_available(), reason="git is required for this test")
def test_build_source_bundle_respects_gitignore_for_git_checkouts(tmp_path) -> None:
    subprocess.run(["git", "init"], cwd=tmp_path, check=True)
    subprocess.run(
        ["git", "config", "user.email", "test@example.com"],
        cwd=tmp_path,
        check=True,
    )
    subprocess.run(
        ["git", "config", "user.name", "Test User"],
        cwd=tmp_path,
        check=True,
    )
    (tmp_path / ".gitignore").write_text(".env\n.dari/\n", encoding="utf-8")
    (tmp_path / "dari.yml").write_text(
        "\n".join(
            [
                "name: support-agent",
                "sdk: openai-agents",
                "entrypoint: agent.py:agent",
            ]
        ),
        encoding="utf-8",
    )
    (tmp_path / "agent.py").write_text("agent = object()\n", encoding="utf-8")
    (tmp_path / ".env").write_text("SECRET=1\n", encoding="utf-8")
    (tmp_path / ".dari").mkdir()
    (tmp_path / ".dari" / "deploy-state.json").write_text("{}", encoding="utf-8")
    subprocess.run(["git", "add", ".gitignore", "dari.yml", "agent.py"], cwd=tmp_path, check=True)
    subprocess.run(["git", "commit", "-m", "initial"], cwd=tmp_path, check=True)

    bundle = build_source_bundle(tmp_path)

    with tarfile.open(fileobj=io.BytesIO(bundle.content), mode="r:gz") as archive:
        names = sorted(archive.getnames())

    assert names == [".gitignore", "agent.py", "dari.yml"]


def test_build_source_bundle_rejects_symlinks(tmp_path) -> None:
    (tmp_path / "dari.yml").write_text(
        "\n".join(
            [
                "name: support-agent",
                "sdk: openai-agents",
                "entrypoint: agent.py:agent",
            ]
        ),
        encoding="utf-8",
    )
    (tmp_path / "agent.py").write_text("agent = object()\n", encoding="utf-8")
    (tmp_path / "linked.py").symlink_to(tmp_path / "agent.py")

    with pytest.raises(ValueError, match="symlink"):
        build_source_bundle(tmp_path)


def test_collect_source_metadata_captures_optional_ci_context() -> None:
    metadata = collect_source_metadata(
        {
            "GITHUB_SHA": "abc123",
            "GITHUB_RUN_ID": "42",
        }
    )

    assert metadata == {
        "commit_sha": "abc123",
        "github_run_id": "42",
    }


def test_prepare_deploy_request_includes_manifest_and_source_metadata(tmp_path) -> None:
    (tmp_path / "dari.yml").write_text(
        "\n".join(
            [
                "name: support-agent",
                "sdk: opencode",
                "entrypoint: src/agent.ts:agent",
            ]
        ),
        encoding="utf-8",
    )
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "agent.ts").write_text("export const agent = {};\n", encoding="utf-8")

    prepared = prepare_deploy_request(
        tmp_path,
        environ={"GITHUB_SHA": "deadbeef"},
    )

    assert prepared.endpoint == "/v1/agents"
    assert prepared.payload["name"] == "support-agent"
    assert prepared.payload["manifest"]["sdk"] == "opencode"
    assert prepared.payload["source"]["metadata"] == {"commit_sha": "deadbeef"}
    assert prepared.payload["source"]["bundle_base64"]


def test_deploy_checkout_posts_create_agent_payload_to_control_plane(tmp_path) -> None:
    (tmp_path / "dari.yml").write_text(
        "\n".join(
            [
                "name: support-agent",
                "sdk: openai-agents",
                "entrypoint: agent.py:agent",
            ]
        ),
        encoding="utf-8",
    )
    (tmp_path / "agent.py").write_text("agent = object()\n", encoding="utf-8")
    captured: dict[str, object] = {}

    class _FakeResponse:
        def __enter__(self):
            return self

        def __exit__(self, exc_type, exc, tb) -> None:
            return None

        def read(self) -> bytes:
            return b'{"id":"agt_123","active_version_id":"ver_1"}'

    def fake_opener(request):
        captured["url"] = request.full_url
        captured["headers"] = dict(request.header_items())
        captured["payload"] = json.loads(request.data.decode("utf-8"))
        return _FakeResponse()

    response = deploy_checkout(
        tmp_path,
        api_url="https://api.example.test",
        api_key="test-api-key",
        environ={"GITHUB_SHA": "abc123"},
        opener=fake_opener,
    )

    assert captured["url"] == "https://api.example.test/v1/agents"
    payload = captured["payload"]
    assert payload["name"] == "support-agent"
    assert payload["manifest"]["entrypoint"] == "agent.py:agent"
    assert payload["source"]["metadata"] == {"commit_sha": "abc123"}
    assert captured["headers"]["Authorization"] == "Bearer test-api-key"
    assert response == {"id": "agt_123", "active_version_id": "ver_1"}


def test_deploy_checkout_persists_agent_id_for_later_publishes(tmp_path) -> None:
    (tmp_path / "dari.yml").write_text(
        "\n".join(
            [
                "name: support-agent",
                "sdk: openai-agents",
                "entrypoint: agent.py:agent",
            ]
        ),
        encoding="utf-8",
    )
    (tmp_path / "agent.py").write_text("agent = object()\n", encoding="utf-8")
    captured_urls: list[str] = []
    responses = iter(
        [
            b'{"id":"agt_123","agent_id":"agt_123","active_version_id":"ver_1"}',
            b'{"agent_id":"agt_123","version_id":"ver_2"}',
        ]
    )

    class _FakeResponse:
        def __init__(self, payload: bytes) -> None:
            self._payload = payload

        def __enter__(self):
            return self

        def __exit__(self, exc_type, exc, tb) -> None:
            return None

        def read(self) -> bytes:
            return self._payload

    def fake_opener(request):
        captured_urls.append(request.full_url)
        return _FakeResponse(next(responses))

    deploy_checkout(
        tmp_path,
        api_url="https://api.example.test",
        api_key="test-api-key",
        opener=fake_opener,
    )
    prepared = prepare_deploy_request(
        tmp_path,
        api_url="https://api.example.test",
    )
    deploy_checkout(
        tmp_path,
        api_url="https://api.example.test",
        api_key="test-api-key",
        opener=fake_opener,
    )

    assert captured_urls == [
        "https://api.example.test/v1/agents",
        "https://api.example.test/v1/agents/agt_123/versions",
    ]
    assert prepared.endpoint == "/v1/agents/agt_123/versions"
    state_path = tmp_path / ".dari" / "deploy-state.json"
    assert state_path.exists()
    assert json.loads(state_path.read_text(encoding="utf-8")) == {
        "agents": {"https://api.example.test": "agt_123"},
        "version": 1,
    }


def test_main_supports_dry_run_output(tmp_path, capsys) -> None:
    (tmp_path / "dari.yml").write_text(
        "\n".join(
            [
                "name: support-agent",
                "sdk: openai-agents",
                "entrypoint: agent.py:agent",
            ]
        ),
        encoding="utf-8",
    )
    (tmp_path / "agent.py").write_text("agent = object()\n", encoding="utf-8")

    exit_code = main(["deploy", str(tmp_path), "--dry-run"])
    output = json.loads(capsys.readouterr().out)

    assert exit_code == 0
    assert output["endpoint"] == "/v1/agents"
    assert output["payload"]["manifest"]["name"] == "support-agent"

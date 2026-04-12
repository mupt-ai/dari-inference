from __future__ import annotations

from types import SimpleNamespace

from google.cloud.devtools import cloudbuild_v1

from agent_host.execution.runtime_images import (
    CloudBuildRuntimeImageBuilder,
    RuntimeImageBuildRequest,
)


def test_cloud_build_runtime_image_builder_uses_valid_build_tags() -> None:
    request = RuntimeImageBuildRequest(
        version_id="ver_123",
        source_snapshot_id="src_456",
        source_bucket="test-bucket",
        source_object_key="source-snapshots/src_456/bundle.tar.gz",
        source_archive_sha256="abc123",
        dockerfile_path="Dockerfile",
    )
    completed = SimpleNamespace(
        status=cloudbuild_v1.Build.Status.SUCCESS,
        name="operations/builds/test-build",
        log_url="https://console.cloud.google.com/cloud-build/builds/test-build",
        results=SimpleNamespace(
            images=[
                SimpleNamespace(
                    name="us-central1-docker.pkg.dev/test-project/agent-host/ver_123",
                    digest="sha256:deadbeef",
                )
            ]
        ),
    )

    class FakeOperation:
        def __init__(self, result_build: cloudbuild_v1.Build) -> None:
            self._result_build = result_build
            self.timeout: int | None = None

        def result(self, timeout: int) -> cloudbuild_v1.Build:
            self.timeout = timeout
            return self._result_build

    class FakeClient:
        def __init__(self, result_build: cloudbuild_v1.Build) -> None:
            self._result_build = result_build
            self.calls: list[SimpleNamespace] = []
            self.operation = FakeOperation(result_build)

        def create_build(
            self, *, project_id: str, build: cloudbuild_v1.Build
        ) -> FakeOperation:
            self.calls.append(
                SimpleNamespace(
                    project_id=project_id,
                    build=build,
                )
            )
            return self.operation

    fake_client = FakeClient(completed)
    builder = CloudBuildRuntimeImageBuilder(
        repository_url="us-central1-docker.pkg.dev/test-project/agent-host",
        build_service_account_email="builder@test-project.iam.gserviceaccount.com",
        build_timeout_seconds=900,
        client=fake_client,
    )

    result = builder._build_runtime_image_sync(request)

    assert result.runtime_image_ref == (
        "us-central1-docker.pkg.dev/test-project/agent-host/ver_123"
        "@sha256:deadbeef"
    )
    assert result.runtime_image_digest == "sha256:deadbeef"
    assert fake_client.operation.timeout == 960
    assert len(fake_client.calls) == 1
    assert fake_client.calls[0].project_id == "test-project"
    assert list(fake_client.calls[0].build.tags) == [
        "agent-host",
        "runtime-image",
        "version-ver_123",
        "snapshot-src_456",
    ]

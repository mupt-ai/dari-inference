#!/usr/bin/env python3
"""Run a local end-to-end smoke for manifest-backed E2B session sandboxes."""

from __future__ import annotations
# ruff: noqa: E402

import asyncio
import hashlib
import io
import os
from pathlib import Path
import sys
import tarfile
from typing import Any
from uuid import uuid4

from sqlalchemy import select
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import StaticPool
from temporalio import activity
from temporalio.exceptions import WorkflowAlreadyStartedError
from temporalio.testing import WorkflowEnvironment
from temporalio.worker import Worker

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "services" / "worker"))

from app.activities import SessionWorkflowActivities
from app.activity_names import (
    INITIALIZE_PI_WORKFLOW_STATE_ACTIVITY_NAME,
    STEP_PI_WORKFLOW_STATE_ACTIVITY_NAME,
)
from app.workflow import SessionWorkflow
from agent_host.application import (
    AgentPublishingService,
    MessageService,
    OrganizationCredentialService,
    OrganizationService,
    SESSION_WORKFLOW_NAME,
    SESSION_WORKFLOW_WAKE_SIGNAL,
    SessionExecutionService,
    SessionService,
    SourceSnapshotService,
    build_create_source_snapshot_request,
)
from agent_host.contracts import (
    AgentManifest,
    CreateAgentRequest,
    PiPreparedProviderRequest,
    PiToolExecutionRequest,
    PiWorkflowKernelInitializeRequest,
    PiWorkflowKernelInitializeResult,
    PiWorkflowKernelState,
    PiWorkflowKernelStepRequest,
    PiWorkflowKernelStepResult,
    PiWorkflowSnapshotRef,
    SessionTurnResult,
    SessionWorkflowInput,
    SessionWorkflowWakeSignal,
    UpsertOrganizationCredentialRequest,
    UserMessageEventRequest,
)
from agent_host.db import (
    Organization,
    SessionSandbox,
    Version,
    build_async_session_factory,
    metadata,
)
from agent_host.domain import ExecutionBackendProvider
from agent_host.execution import (
    E2BPreparedRuntimeBuilder,
    E2BSessionSandboxBackend,
    ExecutionBackendResolver,
    InMemoryObjectStore,
    InsecureTestCredentialCipher,
    OrganizationCredentialResolver,
    PiOpenAIResponsesExecutor,
    PreparedRuntimeCleanupRequest,
    PiToolSandboxExecutor,
    SessionRuntimeEnvironmentResolver,
    SessionSandboxBackendRegistry,
    SessionSandboxManager,
)
from agent_host.execution.prepared_runtimes import (
    build_prepared_runtime_ref,
)

SESSION_TASK_QUEUE = f"dari-sessions-e2e-{uuid4().hex[:8]}"
PI_KERNEL_TASK_QUEUE = f"dari-pi-kernel-e2e-{uuid4().hex[:8]}"
SOURCE_SNAPSHOT_BUCKET = "test-source-snapshots"
TEST_API_KEY = "test-api-key"
OPENAI_CREDENTIAL_NAME = "OPENAI_API_KEY"
DEFAULT_OPENAI_MODEL = "gpt-5.4"
DEFAULT_OPENAI_BASE_URL = "https://api.openai.com/v1"


class FakePiKernelActivities:
    """Minimal PI kernel activities that drive one provider call and two tool calls."""

    def __init__(
        self, *, expected_prompt: str, openai_model: str, openai_base_url: str
    ):
        self._expected_prompt = expected_prompt
        self._openai_model = openai_model
        self._openai_base_url = openai_base_url
        self._modes_by_message_id: dict[str, str] = {}

    @activity.defn(name=INITIALIZE_PI_WORKFLOW_STATE_ACTIVITY_NAME)
    async def initialize_workflow_state(
        self,
        request: PiWorkflowKernelInitializeRequest,
    ) -> PiWorkflowKernelInitializeResult:
        runtime_metadata = request.version_runtime_metadata_json or {}
        agent_host = runtime_metadata.get("agent_host")
        if not isinstance(agent_host, dict):
            raise RuntimeError("Expected runtime_metadata.agent_host to be present.")
        managed_resources = agent_host.get("managed_resources")
        if not isinstance(managed_resources, dict):
            raise RuntimeError(
                "Expected runtime_metadata.agent_host.managed_resources to be present."
            )
        system_prompt = managed_resources.get("system_prompt")
        if system_prompt != self._expected_prompt:
            raise RuntimeError(
                "Manifest prompt text was not merged into runtime metadata."
            )

        message_text = _first_text_part(request.message_parts)
        if "prime sandbox" in message_text:
            mode = "prime"
        elif "check sandbox reuse" in message_text:
            mode = "reuse"
        else:
            raise RuntimeError(f"Unexpected message text {message_text!r}.")
        self._modes_by_message_id[request.message_id] = mode

        return PiWorkflowKernelInitializeResult(
            state=PiWorkflowKernelState(
                session_id=request.session_id,
                message_id=request.message_id,
                attempt=request.attempt,
                snapshot_ref=PiWorkflowSnapshotRef(
                    bucket="local-test",
                    object_key=(
                        f"workflow-snapshots/{request.session_id}/{request.message_id}.json"
                    ),
                ),
            ),
            next_command_json={"type": "prepare_prompt"},
        )

    @activity.defn(name=STEP_PI_WORKFLOW_STATE_ACTIVITY_NAME)
    async def step_workflow_state(
        self,
        request: PiWorkflowKernelStepRequest,
    ) -> PiWorkflowKernelStepResult:
        message_id = request.state.message_id
        mode = self._modes_by_message_id[message_id]
        command_type = request.command_json.get("type")

        if mode == "prime":
            return self._step_prime(request, command_type)
        if mode == "reuse":
            return self._step_reuse(request, command_type)
        raise RuntimeError(f"Unexpected fake PI kernel mode {mode!r}.")

    def _step_prime(
        self,
        request: PiWorkflowKernelStepRequest,
        command_type: object,
    ) -> PiWorkflowKernelStepResult:
        if command_type == "prepare_prompt":
            return PiWorkflowKernelStepResult(
                state=request.state,
                next_action="complete_provider_response",
                prepared_provider_request=PiPreparedProviderRequest(
                    model_json={
                        "id": self._openai_model,
                        "api": "openai-responses",
                        "provider": "openai",
                        "baseUrl": self._openai_base_url,
                        "reasoning": False,
                        "input": ["text"],
                    },
                    context_json={
                        "systemPrompt": self._expected_prompt,
                        "messages": [
                            {
                                "role": "user",
                                "content": "Reply in one short sentence confirming you are live.",
                            }
                        ],
                    },
                    options_json={
                        "temperature": 0,
                        "maxTokens": 32,
                    },
                ),
            )

        if command_type == "complete_provider_response":
            events = request.command_json.get("events")
            if not isinstance(events, list):
                raise RuntimeError(
                    "Expected provider completion events in fake PI step."
                )
            if any(
                isinstance(event, dict) and event.get("type") == "error"
                for event in events
            ):
                raise RuntimeError(f"Provider call failed: {events!r}")
            if not any(
                isinstance(event, dict) and event.get("type") == "text_delta"
                for event in events
            ):
                raise RuntimeError(
                    f"Expected provider call to emit at least one text_delta event: {events!r}"
                )
            return PiWorkflowKernelStepResult(
                state=request.state,
                next_action="complete_tool_call",
                tool_execution_requests=(
                    PiToolExecutionRequest(
                        tool_call_id="tool_prime",
                        tool_name="bash",
                        raw_arguments={
                            "command": (
                                "test -x /usr/local/bin/manifest-image-sentinel"
                                " || { echo manifest-image-missing >&2; exit 1; };"
                                " printf 'sticky-state' > remember.txt"
                                " && cat /bundle/prompts/system.md"
                            )
                        },
                        args={
                            "command": (
                                "test -x /usr/local/bin/manifest-image-sentinel"
                                " || { echo manifest-image-missing >&2; exit 1; };"
                                " printf 'sticky-state' > remember.txt"
                                " && cat /bundle/prompts/system.md"
                            )
                        },
                    ),
                ),
            )

        if command_type == "complete_tool_call":
            tool_result = request.command_json.get("result")
            prompt_text = _extract_text_content(tool_result)
            if self._expected_prompt.strip() not in prompt_text:
                raise RuntimeError(
                    "Expected first tool call to read the prompt file from /bundle."
                )
            return PiWorkflowKernelStepResult(
                state=request.state,
                next_action="completed",
                terminal_turn_result=SessionTurnResult(
                    status="completed",
                    output={
                        "parts": [
                            {
                                "type": "text",
                                "text": "prime ok",
                            }
                        ]
                    },
                ),
            )

        raise RuntimeError(f"Unexpected prime step command {command_type!r}.")

    def _step_reuse(
        self,
        request: PiWorkflowKernelStepRequest,
        command_type: object,
    ) -> PiWorkflowKernelStepResult:
        if command_type == "prepare_prompt":
            return PiWorkflowKernelStepResult(
                state=request.state,
                next_action="complete_tool_call",
                tool_execution_requests=(
                    PiToolExecutionRequest(
                        tool_call_id="tool_reuse",
                        tool_name="bash",
                        raw_arguments={"command": "cat remember.txt"},
                        args={"command": "cat remember.txt"},
                    ),
                ),
            )

        if command_type == "complete_tool_call":
            tool_result = request.command_json.get("result")
            remembered = _extract_text_content(tool_result).strip()
            if remembered != "sticky-state":
                raise RuntimeError(
                    "Expected second tool call to see workspace state from the first turn."
                )
            return PiWorkflowKernelStepResult(
                state=request.state,
                next_action="completed",
                terminal_turn_result=SessionTurnResult(
                    status="completed",
                    output={
                        "parts": [
                            {
                                "type": "text",
                                "text": f"reuse ok: {remembered}",
                            }
                        ]
                    },
                ),
            )

        raise RuntimeError(f"Unexpected reuse step command {command_type!r}.")


async def main() -> int:
    e2b_api_key = _require_env("E2B_API_KEY")
    openai_api_key = _require_env("OPENAI_API_KEY")
    openai_model = os.environ.get("OPENAI_MODEL", DEFAULT_OPENAI_MODEL)
    openai_base_url = os.environ.get("OPENAI_BASE_URL", DEFAULT_OPENAI_BASE_URL)

    archive_bytes, manifest, prompt_text = _build_example_bundle(
        e2b_api_key=e2b_api_key,
        openai_model=openai_model,
        openai_base_url=openai_base_url,
    )

    engine = create_async_engine(
        "sqlite+aiosqlite:///:memory:",
        poolclass=StaticPool,
    )
    session_factory = build_async_session_factory(engine)
    object_store = InMemoryObjectStore()
    credential_cipher = InsecureTestCredentialCipher()
    organization_service = OrganizationService()
    credential_service = OrganizationCredentialService(cipher=credential_cipher)
    source_snapshot_service = SourceSnapshotService(
        bucket=SOURCE_SNAPSHOT_BUCKET,
        object_store=object_store,
    )
    message_service = MessageService()
    session_service = SessionService()

    async with engine.begin() as connection:
        await connection.run_sync(metadata.create_all)

    auth_context, principal_user_id = await _ensure_test_org(
        session_factory=session_factory,
        organization_service=organization_service,
        api_key=TEST_API_KEY,
    )
    principal_id = auth_context.organization_id
    api_key_id = auth_context.api_key_id

    async with session_factory() as session:
        await credential_service.upsert_credential(
            session,
            principal_id,
            UpsertOrganizationCredentialRequest(
                name=OPENAI_CREDENTIAL_NAME,
                value=openai_api_key,
            ),
            user_id=principal_user_id,
        )
        await credential_service.upsert_credential(
            session,
            principal_id,
            UpsertOrganizationCredentialRequest(
                name="E2B_API_KEY",
                value=e2b_api_key,
            ),
            user_id=principal_user_id,
        )

    organization_credential_resolver = OrganizationCredentialResolver(
        session_factory,
        cipher=credential_cipher,
    )
    runtime_environment_resolver = SessionRuntimeEnvironmentResolver(
        session_factory,
        credential_resolver=organization_credential_resolver,
    )
    execution_backend_resolver = ExecutionBackendResolver(
        session_factory,
        cipher=credential_cipher,
        credential_resolver=organization_credential_resolver,
    )
    publishing_service = AgentPublishingService(
        object_store=object_store,
        organization_credential_resolver=organization_credential_resolver,
        prepared_runtime_builder=E2BPreparedRuntimeBuilder(
            backend_resolver=execution_backend_resolver
        ),
    )

    async with session_factory() as session:
        snapshot = await source_snapshot_service.ingest_source_snapshot(
            session,
            build_create_source_snapshot_request(
                archive_sha256=hashlib.sha256(archive_bytes).hexdigest(),
                size_bytes=len(archive_bytes),
                metadata={"commit_sha": "local-manifest-sandbox-e2e"},
            ),
            archive_bytes=archive_bytes,
            principal_id=principal_id,
            api_key_id=api_key_id,
        )
    print(f"source snapshot ready: {snapshot.source_snapshot_id}")

    async with session_factory() as session:
        created_agent = await publishing_service.create_agent(
            session,
            CreateAgentRequest(
                name=manifest.name,
                source_snapshot_id=snapshot.source_snapshot_id,
                manifest=manifest,
            ),
            principal_id=principal_id,
            api_key_id=api_key_id,
        )
        version = await session.get(Version, created_agent.version_id)
    if version is None:
        raise RuntimeError("Published version disappeared before the smoke test ran.")

    agent_id = created_agent.agent_id
    version_id = created_agent.version_id
    manifest_template_id = _extract_manifest_template_id(version.runtime_metadata_json)
    print(f"agent created: {agent_id} version={version_id}")

    async with session_factory() as session:
        created_session = await session_service.create_session(
            session,
            agent_id,
            principal_id=principal_id,
        )
    print(f"session created: {created_session.id}")
    session_sandbox_manager = SessionSandboxManager(
        session_factory,
        object_store=object_store,
        source_snapshot_bucket=SOURCE_SNAPSHOT_BUCKET,
        backend_resolver=execution_backend_resolver,
        credential_resolver=organization_credential_resolver,
        backend_registry=SessionSandboxBackendRegistry(
            {
                ExecutionBackendProvider.E2B: E2BSessionSandboxBackend(),
            }
        ),
        sandbox_timeout_seconds=900,
    )
    pi_tool_sandbox_executor = PiToolSandboxExecutor(
        session_sandbox_manager=session_sandbox_manager,
        runtime_environment_resolver=runtime_environment_resolver,
        command_timeout_seconds=900,
    )
    activities = SessionWorkflowActivities(
        session_factory=session_factory,
        execution_service=SessionExecutionService(
            session_factory,
            message_service=message_service,
            object_store=object_store,
        ),
        pi_openai_responses_executor=PiOpenAIResponsesExecutor(
            object_store=object_store,
            runtime_environment_resolver=runtime_environment_resolver,
            timeout_seconds=120,
        ),
        pi_tool_sandbox_executor=pi_tool_sandbox_executor,
        session_sandbox_manager=session_sandbox_manager,
    )
    fake_pi_kernel = FakePiKernelActivities(
        expected_prompt=prompt_text,
        openai_model=openai_model,
        openai_base_url=openai_base_url,
    )

    environment = await WorkflowEnvironment.start_local()
    session_worker = Worker(
        environment.client,
        task_queue=SESSION_TASK_QUEUE,
        activities=[
            activities.claim_next_queued_message,
            activities.prepare_session_execution,
            activities.provision_session_sandbox,
            activities.persist_pi_kernel_progress,
            activities.run_pi_provider_call,
            activities.run_pi_tool_call,
            activities.run_pi_compaction,
            activities.suspend_session_sandbox_if_present,
            activities.complete_processed_message,
        ],
        workflows=[SessionWorkflow],
    )
    pi_kernel_worker = Worker(
        environment.client,
        task_queue=PI_KERNEL_TASK_QUEUE,
        activities=[
            fake_pi_kernel.initialize_workflow_state,
            fake_pi_kernel.step_workflow_state,
        ],
    )
    session_worker_task = asyncio.create_task(session_worker.run())
    pi_kernel_worker_task = asyncio.create_task(pi_kernel_worker.run())

    active_sandbox_id: str | None = None
    prepared_runtime_cleanup = E2BPreparedRuntimeBuilder(
        backend_resolver=execution_backend_resolver,
    )
    try:
        first_message_id = await _enqueue_message_and_wake_workflow(
            client=environment.client,
            message_service=message_service,
            session_factory=session_factory,
            principal_id=principal_id,
            session_id=created_session.id,
            text="prime sandbox and run a real provider call",
        )
        first_message = await _wait_for_message_terminal(
            message_service=message_service,
            session_factory=session_factory,
            principal_id=principal_id,
            session_id=created_session.id,
            message_id=first_message_id,
        )
        if first_message.status.value != "completed":
            raise RuntimeError(f"First message failed: {first_message.output!r}")
        print(f"first message completed: {first_message.id}")

        first_session_sandbox = await _get_session_sandbox(
            session_factory=session_factory,
            session_id=created_session.id,
        )
        if first_session_sandbox is None:
            raise RuntimeError("Expected the first turn to persist a session sandbox.")
        if first_session_sandbox.provider.value != "e2b":
            raise RuntimeError(
                f"Expected session sandbox provider 'e2b', got {first_session_sandbox.provider.value!r}."
            )
        active_sandbox_id = _require_provider_sandbox_id(
            first_session_sandbox.provider_handle_json
        )
        print(
            "first sandbox provisioned:"
            f" session_sandbox_id={first_session_sandbox.id}"
            f" provider_sandbox_id={active_sandbox_id}"
        )

        second_message_id = await _enqueue_message_and_wake_workflow(
            client=environment.client,
            message_service=message_service,
            session_factory=session_factory,
            principal_id=principal_id,
            session_id=created_session.id,
            text="check sandbox reuse",
        )
        second_message = await _wait_for_message_terminal(
            message_service=message_service,
            session_factory=session_factory,
            principal_id=principal_id,
            session_id=created_session.id,
            message_id=second_message_id,
        )
        if second_message.status.value != "completed":
            raise RuntimeError(f"Second message failed: {second_message.output!r}")
        second_output = _extract_text_content(second_message.output)
        if second_output.strip() != "reuse ok: sticky-state":
            raise RuntimeError(
                "Expected second turn to confirm workspace reuse, got "
                f"{second_output!r}."
            )
        print(f"second message completed: {second_message.id}")

        second_session_sandbox = await _get_session_sandbox(
            session_factory=session_factory,
            session_id=created_session.id,
        )
        if second_session_sandbox is None:
            raise RuntimeError("Session sandbox disappeared before the second turn.")
        if second_session_sandbox.id != first_session_sandbox.id:
            raise RuntimeError("Expected the same session sandbox record to be reused.")
        if (
            _require_provider_sandbox_id(second_session_sandbox.provider_handle_json)
            != active_sandbox_id
        ):
            raise RuntimeError("Expected the same provider sandbox id to be reused.")

        print(
            "verified sandbox reuse:"
            f" session_sandbox_id={second_session_sandbox.id}"
            f" provider_sandbox_id={active_sandbox_id}"
        )
        print("manifest sandbox e2e passed")
        return 0
    finally:
        try:
            if active_sandbox_id is not None:
                session_sandbox = await _get_session_sandbox(
                    session_factory=session_factory,
                    session_id=created_session.id,
                )
                if session_sandbox is not None:
                    await session_sandbox_manager.terminate_session_sandbox(
                        session_sandbox.id
                    )
            if manifest_template_id is not None:
                await prepared_runtime_cleanup.delete_prepared_runtime(
                    PreparedRuntimeCleanupRequest(
                        provider=ExecutionBackendProvider.E2B,
                        prepared_ref=build_prepared_runtime_ref(
                            version_id=version_id,
                            execution_backend_id=None,
                            provider=ExecutionBackendProvider.E2B,
                        ),
                        provider_api_key=e2b_api_key,
                        metadata_json={"template_id": manifest_template_id},
                    )
                )
        finally:
            await session_worker.shutdown()
            await pi_kernel_worker.shutdown()
            await asyncio.gather(
                session_worker_task,
                pi_kernel_worker_task,
                return_exceptions=True,
            )
            await environment.shutdown()
            await engine.dispose()


async def _ensure_test_org(
    *,
    session_factory,
    organization_service: OrganizationService,
    api_key: str,
) -> tuple[Any, str]:
    async with session_factory() as session:
        auth_context = await organization_service.ensure_test_api_key(
            session,
            plaintext_key=api_key,
        )
        organization = await session.get(Organization, auth_context.organization_id)
        if organization is None:
            raise RuntimeError(
                "Expected ensure_test_api_key to create an organization."
            )
        return auth_context, organization.created_by_user_id


async def _enqueue_message_and_wake_workflow(
    *,
    client,
    message_service: MessageService,
    session_factory,
    principal_id: str,
    session_id: str,
    text: str,
) -> str:
    async with session_factory() as session:
        events = await message_service.send_session_events(
            session,
            session_id=session_id,
            principal_id=principal_id,
            events=[
                UserMessageEventRequest(
                    content=[{"type": "text", "text": text}],
                )
            ],
        )
    message_id = events[0].message_id
    await _start_or_signal_session_workflow(client=client, session_id=session_id)
    return message_id


async def _start_or_signal_session_workflow(*, client, session_id: str) -> None:
    try:
        await client.start_workflow(
            SESSION_WORKFLOW_NAME,
            SessionWorkflowInput(
                session_id=session_id,
                idle_timeout_seconds=300,
                pi_kernel_task_queue=PI_KERNEL_TASK_QUEUE,
            ),
            id=session_id,
            task_queue=SESSION_TASK_QUEUE,
        )
    except WorkflowAlreadyStartedError:
        pass

    handle = client.get_workflow_handle(session_id)
    await handle.signal(
        SESSION_WORKFLOW_WAKE_SIGNAL,
        SessionWorkflowWakeSignal(trigger="message_enqueued"),
    )


async def _wait_for_message_terminal(
    *,
    message_service: MessageService,
    session_factory,
    principal_id: str,
    session_id: str,
    message_id: str,
    timeout_seconds: float = 180,
):
    deadline = asyncio.get_running_loop().time() + timeout_seconds
    while True:
        async with session_factory() as session:
            message = await message_service.get_message(
                session,
                session_id=session_id,
                message_id=message_id,
                principal_id=principal_id,
            )
        if message.status.value in {"completed", "failed"}:
            return message
        if asyncio.get_running_loop().time() >= deadline:
            raise RuntimeError(f"Timed out waiting for message {message_id!r}.")
        await asyncio.sleep(1)


async def _get_session_sandbox(
    *, session_factory, session_id: str
) -> SessionSandbox | None:
    async with session_factory() as session:
        result = await session.execute(
            select(SessionSandbox).where(SessionSandbox.session_id == session_id)
        )
        return result.scalar_one_or_none()


def _extract_manifest_template_id(
    runtime_metadata_json: dict[str, Any] | None,
) -> str | None:
    if not isinstance(runtime_metadata_json, dict):
        return None
    agent_host = runtime_metadata_json.get("agent_host")
    if not isinstance(agent_host, dict):
        return None
    manifest_runtime = agent_host.get("manifest_sandbox_prepared_runtime")
    if not isinstance(manifest_runtime, dict):
        return None
    template_id = manifest_runtime.get("template_id")
    if not isinstance(template_id, str) or not template_id.strip():
        return None
    return template_id


def _build_example_bundle(
    *,
    e2b_api_key: str,
    openai_model: str,
    openai_base_url: str,
) -> tuple[bytes, AgentManifest, str]:
    example_root = ROOT / "examples" / "hello-pi"
    prompt_text = (example_root / "prompts" / "system.md").read_text(encoding="utf-8")
    archive_manifest_text = "\n".join(
        [
            "name: hello-pi",
            "harness: pi",
            "",
            "instructions:",
            "  system: prompts/system.md",
            "",
            "runtime:",
            "  dockerfile: Dockerfile",
            "",
            "llm:",
            f"  model: {openai_model}",
            f"  base_url: {openai_base_url}",
            f"  api_key_secret: {OPENAI_CREDENTIAL_NAME}",
            "",
            "sandbox:",
            "  provider: e2b",
            "  provider_api_key_secret: E2B_API_KEY",
            "",
            "tools:",
            "  - name: repo_search",
            "    path: tools/repo_search",
            "    kind: main",
            "  - name: sandbox.exec",
            "    kind: ephemeral",
            "",
            "env:",
            "  APP_ENV: example",
            "",
        ]
    )
    request_manifest = AgentManifest.from_mapping(
        {
            "name": "hello-pi",
            "harness": "pi",
            "instructions": {"system": "prompts/system.md"},
            "runtime": {"dockerfile": "Dockerfile"},
            "sandbox": {
                "provider": "e2b",
                "provider_api_key_secret": "E2B_API_KEY",
            },
            "llm": {
                "model": openai_model,
                "base_url": openai_base_url,
                "api_key_secret": OPENAI_CREDENTIAL_NAME,
            },
            "built_in_tools": [
                {
                    "name": "sandbox.exec",
                    "execution_mode": "ephemeral",
                }
            ],
            "custom_tools": [
                {
                    "name": "repo_search",
                    "source_name": "repo_search",
                    "source_path": "tools/repo_search",
                    "description": "Search the checked-out repository for matching content.",
                    "input_schema": "tools/repo_search/input.schema.json",
                    "runtime": "typescript",
                    "handler": "tools/repo_search/handler.ts:main",
                    "execution_mode": "main",
                    "retries": 2,
                    "timeout_seconds": 20,
                }
            ],
            "env": {
                "APP_ENV": "example",
            },
        }
    )

    buffer = io.BytesIO()
    with tarfile.open(
        fileobj=buffer, mode="w:gz", format=tarfile.PAX_FORMAT
    ) as archive:
        for path in sorted(example_root.rglob("*")):
            if not path.is_file():
                continue
            relative_path = path.relative_to(example_root).as_posix()
            if relative_path == "dari.yml":
                payload = archive_manifest_text.encode("utf-8")
            elif relative_path == "Dockerfile":
                payload = (
                    "FROM node:20-bookworm\n"
                    "RUN printf '#!/bin/sh\\necho manifest-image-ok\\n' "
                    "> /usr/local/bin/manifest-image-sentinel "
                    "&& chmod +x /usr/local/bin/manifest-image-sentinel\n"
                    "WORKDIR /bundle\n"
                    "COPY . /bundle\n"
                ).encode("utf-8")
            else:
                payload = path.read_bytes()
            member = tarfile.TarInfo(relative_path)
            member.size = len(payload)
            member.mode = 0o644
            member.mtime = 0
            archive.addfile(member, io.BytesIO(payload))
    return buffer.getvalue(), request_manifest, prompt_text


def _extract_text_content(payload: object) -> str:
    if not isinstance(payload, dict):
        raise RuntimeError(f"Expected dict payload, got {type(payload).__name__}.")
    content = payload.get("content")
    if not isinstance(content, list):
        content = payload.get("parts")
    if not isinstance(content, list):
        raise RuntimeError("Expected tool/message output to contain text parts.")
    parts: list[str] = []
    for item in content:
        if isinstance(item, dict) and item.get("type") == "text":
            text = item.get("text")
            if isinstance(text, str):
                parts.append(text)
    if not parts:
        raise RuntimeError(f"Expected text content in payload {payload!r}.")
    return "\n".join(parts)


def _first_text_part(message_parts: list[dict[str, Any]]) -> str:
    for part in message_parts:
        if part.get("type") == "text":
            text = part.get("text")
            if isinstance(text, str) and text:
                return text
    raise RuntimeError("Expected at least one text message part.")


def _require_provider_sandbox_id(provider_handle_json: object) -> str:
    if not isinstance(provider_handle_json, dict):
        raise RuntimeError("Expected session sandbox provider handle to be a dict.")
    sandbox_id = provider_handle_json.get("sandbox_id")
    if not isinstance(sandbox_id, str) or not sandbox_id:
        raise RuntimeError("Expected provider_handle_json.sandbox_id to be present.")
    return sandbox_id


def _require_env(name: str) -> str:
    value = os.environ.get(name)
    if not value:
        raise RuntimeError(f"{name} must be set.")
    return value


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))

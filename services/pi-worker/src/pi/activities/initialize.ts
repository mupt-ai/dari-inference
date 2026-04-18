import { mkdtemp, mkdir, rm, writeFile } from "node:fs/promises";
import { tmpdir } from "node:os";
import { dirname, join } from "node:path";

import type {
	PiWorkflowSnapshotRef,
	SnapshotStore,
} from "../../snapshot_store.ts";
import { SNAPSHOT_SCHEMA_VERSION } from "../internal.ts";
import { applyManifestLlmConfig, buildInitialWorkflowInput } from "../manifest.ts";
import { loadPiModule } from "../pi_module.ts";
import { createAgentHostSessionStepRuntime } from "../runtime/agent_host.ts";
import { buildManagedRuntimeConfigPayload } from "../runtime/managed_config.ts";
import {
	EnvironmentSnapshotSchema,
	InitializeRequestSchema,
	SessionLogSnapshotSchema,
	type InitializeRequest,
} from "../schemas.ts";

export async function initializeWorkflowState(
	rawRequest: unknown,
	snapshotStore: SnapshotStore,
) {
	const request = InitializeRequestSchema.parse(rawRequest);
	const pi = await loadPiModule();
	let environment: Record<string, unknown> | undefined;
	let sessionLog: Record<string, unknown> | undefined;

	if (request.snapshot_ref) {
		const existing = await snapshotStore.readSnapshot(
			request.snapshot_ref as PiWorkflowSnapshotRef,
		);
		environment = existing.environment;
		sessionLog = existing.sessionLog;
	}

	if (!environment || !sessionLog) {
		const bootstrapped = await bootstrapEnvironment(request, pi);
		environment = bootstrapped.environment;
		sessionLog = bootstrapped.sessionLog;
	}

	const prompt = buildInitialWorkflowInput(request.message_parts, environment);
	const workflowState = await pi.initializeWorkflowState(
		prompt,
		environment,
		sessionLog,
	);
	const snapshotRef = await snapshotStore.writeSnapshot(request.session_id, {
		environment,
		sessionLog,
		workflowState,
		schemaVersion: SNAPSHOT_SCHEMA_VERSION,
	});

	return {
		state: buildKernelState(request, snapshotRef),
		next_command_json: { type: "prepare_prompt" },
	};
}

async function bootstrapEnvironment(request: InitializeRequest, pi: any) {
	const sessionManager = pi.SessionManager.inMemory();
	const tempRoot = await mkdtemp(join(tmpdir(), "dari-pi-kernel-"));
	try {
		await materializeManagedRuntime(
			tempRoot,
			request.version_runtime_metadata_json,
			request.managed_custom_tools,
		);
		const runtime = await createAgentHostSessionStepRuntime({
			cwd: tempRoot,
			agentDir: join(tempRoot, ".dari", "pi-agent-host"),
			sessionManager,
			managedSkills: buildManagedSkills(request.managed_skills),
		});
		const environment = EnvironmentSnapshotSchema.parse(
			pi.captureWorkflowEnvironmentSnapshot(runtime.session),
		);
		applyManifestLlmConfig(environment, request.llm_config_json);
		const sessionLog = SessionLogSnapshotSchema.parse(
			pi.captureSessionLogSnapshot(runtime.session.sessionManager),
		);
		return { environment, sessionLog };
	} finally {
		await rm(tempRoot, { recursive: true, force: true });
	}
}

async function materializeManagedRuntime(
	cwd: string,
	runtimeMetadata: InitializeRequest["version_runtime_metadata_json"],
	managedCustomTools: InitializeRequest["managed_custom_tools"],
) {
	const resourceRoot = join(cwd, ".dari", "agent-resources");
	const runtimeConfig = {
		...buildManagedRuntimeConfigPayload(runtimeMetadata),
		customTools: (managedCustomTools ?? []).map((tool) => ({
			name: tool.name,
			description: tool.description,
			inputSchema: tool.input_schema_json,
		})),
	};
	await mkdir(resourceRoot, { recursive: true });
	await writeFile(
		join(resourceRoot, "runtime-config.json"),
		JSON.stringify(runtimeConfig),
		"utf-8",
	);

	const managedResources = runtimeMetadata?.agent_host?.managed_resources;
	for (const resourceFile of managedResources?.files ?? []) {
		const relativePath = (resourceFile.path ?? "").trim();
		if (!relativePath) {
			continue;
		}
		const fullPath = join(resourceRoot, relativePath);
		await mkdir(dirname(fullPath), { recursive: true });
		await writeFile(fullPath, resourceFile.content ?? "", "utf-8");
	}
}

function buildManagedSkills(payload: InitializeRequest["managed_skills"]) {
	if (!payload) {
		return [];
	}
	return payload.map((skill) => ({
		name: skill.name,
		description: skill.description,
		location: skill.location,
		baseDir: skill.base_dir,
		content: skill.content,
		disableModelInvocation: skill.disable_model_invocation ?? false,
	}));
}

function buildKernelState(
	request: InitializeRequest,
	snapshotRef: PiWorkflowSnapshotRef,
) {
	return {
		session_id: request.session_id,
		message_id: request.message_id,
		attempt: request.attempt,
		snapshot_ref: snapshotRef,
	};
}

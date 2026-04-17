import { mkdtemp, mkdir, rm, writeFile } from "node:fs/promises";
import { tmpdir } from "node:os";
import { dirname, join } from "node:path";

import type {
	PiWorkflowSnapshotRef,
	SnapshotStore,
} from "../../snapshot_store.ts";
import {
	SNAPSHOT_SCHEMA_VERSION,
	requireArray,
	requireObject,
	requireString,
	type PiWorkflowKernelInitializeRequest,
} from "../internal.ts";
import { applyManifestLlmConfig, buildInitialWorkflowInput } from "../manifest.ts";
import { loadPiModule } from "../pi_module.ts";
import { createAgentHostSessionStepRuntime } from "../runtime/agent_host.ts";
import {
	buildManagedRuntimeConfigPayload,
	getAgentHostMetadata,
	getManagedResources,
} from "../runtime/managed_config.ts";
import { materializeProjectedSkills } from "../skills_archive.ts";

export async function initializeWorkflowState(
	request: PiWorkflowKernelInitializeRequest,
	snapshotStore: SnapshotStore,
) {
	const pi = await loadPiModule();
	let environment: Record<string, unknown> | undefined;
	let sessionLog: Record<string, unknown> | undefined;

	if (request.snapshot_ref) {
		const existing = await snapshotStore.readSnapshot(request.snapshot_ref);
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

async function bootstrapEnvironment(
	request: PiWorkflowKernelInitializeRequest,
	pi: any,
) {
	const sessionManager = pi.SessionManager.inMemory();
	const tempRoot = await mkdtemp(join(tmpdir(), "dari-pi-kernel-"));
	try {
		await materializeManagedRuntime(
			tempRoot,
			request.version_runtime_metadata_json,
			request.manifest_json,
			request.projected_skills_archive_base64 ?? null,
			request.projected_skills_root ?? null,
			request.managed_custom_tools,
		);
		const runtime = await createAgentHostSessionStepRuntime({
			cwd: tempRoot,
			agentDir: join(tempRoot, ".dari", "pi-agent-host"),
			sessionManager,
		});
		const environment = requireObject(
			pi.captureWorkflowEnvironmentSnapshot(runtime.session),
			"environment",
		);
		applyManifestLlmConfig(environment, request.llm_config_json);
		const sessionLog = requireObject(
			pi.captureSessionLogSnapshot(runtime.session.sessionManager),
			"sessionLog",
		);
		return { environment, sessionLog };
	} finally {
		await rm(tempRoot, { recursive: true, force: true });
	}
}

async function materializeManagedRuntime(
	cwd: string,
	runtimeMetadata: unknown,
	manifestJson: unknown,
	projectedSkillsArchiveBase64: string | null,
	projectedSkillsRoot: string | null,
	managedCustomTools: unknown,
) {
	const resourceRoot = join(cwd, ".dari", "agent-resources");
	const skillPaths = await materializeProjectedSkills(
		manifestJson,
		projectedSkillsArchiveBase64,
		projectedSkillsRoot,
	);
	const runtimeConfig = {
		...buildManagedRuntimeConfigPayload(runtimeMetadata),
		skillPaths,
		customTools: buildManagedCustomTools(managedCustomTools),
	};
	await mkdir(resourceRoot, { recursive: true });
	await writeFile(
		join(resourceRoot, "runtime-config.json"),
		JSON.stringify(runtimeConfig),
		"utf-8",
	);

	const agentHost = getAgentHostMetadata(runtimeMetadata);
	const managedResources = getManagedResources(agentHost);
	for (const resourceFile of managedResources?.files ?? []) {
		const relativePath = String(resourceFile.path ?? "").trim();
		if (!relativePath) {
			continue;
		}
		const fullPath = join(resourceRoot, relativePath);
		await mkdir(dirname(fullPath), { recursive: true });
		await writeFile(fullPath, String(resourceFile.content ?? ""), "utf-8");
	}
}

function buildManagedCustomTools(payload: unknown) {
	if (payload == null) {
		return [];
	}
	const tools = requireArray(payload, "managed_custom_tools");
	return tools.map((item) => {
		const tool = requireObject(item, "managed_custom_tool");
		return {
			name: requireString(tool.name, "managed_custom_tool.name"),
			description: requireString(
				tool.description,
				"managed_custom_tool.description",
			),
			inputSchema: requireObject(
				tool.input_schema_json,
				"managed_custom_tool.input_schema_json",
			),
		};
	});
}

function buildKernelState(
	request: PiWorkflowKernelInitializeRequest,
	snapshotRef: PiWorkflowSnapshotRef,
) {
	return {
		session_id: request.session_id,
		message_id: request.message_id,
		attempt: request.attempt,
		snapshot_ref: snapshotRef,
	};
}

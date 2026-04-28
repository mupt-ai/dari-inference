import type {
	PiWorkflowSnapshotRef,
	SnapshotStore,
} from "../../snapshot_store.ts";
import { SNAPSHOT_SCHEMA_VERSION } from "../internal.ts";
import { applyManifestLlmConfig, buildInitialWorkflowInput } from "../manifest.ts";
import { loadPiModule } from "../pi_module.ts";
import { buildBootstrapEnvironmentInput } from "../runtime/agent_host.ts";
import {
	EnvironmentSnapshotSchema,
	InitializeRequestSchema,
	SessionLogSnapshotSchema,
	type InitializeRequest,
} from "../schemas.ts";

interface PiInitializeModule {
	buildWorkflowEnvironmentSnapshot(input: unknown): unknown;
	emptySessionLogSnapshot(input: { cwd: string; sessionId: string }): unknown;
	initializeWorkflowState(
		prompt: unknown,
		environment: Record<string, unknown>,
		sessionLog: Record<string, unknown>,
	): Promise<unknown>;
}

export async function initializeWorkflowState(
	rawRequest: unknown,
	snapshotStore: SnapshotStore,
) {
	return initializeWorkflowStateWithPi(
		rawRequest,
		snapshotStore,
		(await loadPiModule()) as PiInitializeModule,
	);
}

export async function initializeWorkflowStateWithPi(
	rawRequest: unknown,
	snapshotStore: SnapshotStore,
	pi: PiInitializeModule,
) {
	const request = InitializeRequestSchema.parse(rawRequest);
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
		const bootstrapped = bootstrapEnvironment(pi, request);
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

function bootstrapEnvironment(
	pi: PiInitializeModule,
	request: InitializeRequest,
) {
	const builderInput = buildBootstrapEnvironmentInput(request);
	const environment = EnvironmentSnapshotSchema.parse(
		pi.buildWorkflowEnvironmentSnapshot(builderInput),
	);
	applyManifestLlmConfig(environment, request.llm_config_json);
	const sessionLog = SessionLogSnapshotSchema.parse(
		pi.emptySessionLogSnapshot({
			cwd: builderInput.cwd,
			sessionId: request.session_id,
		}),
	);
	return { environment, sessionLog };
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

import { mkdtemp, mkdir, rm, writeFile } from "node:fs/promises";
import { tmpdir } from "node:os";
import { dirname, join } from "node:path";

import { createAgentHostSessionStepRuntime } from "./agent_host_runtime.ts";
import type {
	PiWorkflowSnapshotBundle,
	PiWorkflowSnapshotRef,
	SnapshotStore,
} from "./snapshot_store.ts";

const SNAPSHOT_SCHEMA_VERSION = 1;
const OPENAI_COMPATIBLE_PROVIDER = "openai";
const OPENAI_COMPATIBLE_API = "openai-responses";

interface ManifestLlmConfig {
	model: string;
	base_url: string;
	api_key_secret: string;
}

type PiWorkflowKernelInitializeRequest = {
	session_id: string;
	message_id: string;
	attempt: number;
	message_parts: unknown;
	version_runtime_metadata_json: unknown;
	llm_config_json?: unknown;
	snapshot_ref?: PiWorkflowSnapshotRef | null;
};

export function createPiKernelActivities(snapshotStore: SnapshotStore) {
	return {
		pi_initialize_workflow_state: async (request: PiWorkflowKernelInitializeRequest) =>
			initializeWorkflowStateActivity(request, snapshotStore),
		pi_step_workflow_state: async (request: any) =>
			stepWorkflowStateActivity(request, snapshotStore),
	};
}

async function initializeWorkflowStateActivity(
	request: PiWorkflowKernelInitializeRequest,
	snapshotStore: SnapshotStore,
) {
	const pi = await loadPiModule();
	let environment: Record<string, unknown> | undefined;
	let sessionLog: Record<string, unknown> | undefined;

	if (request.snapshot_ref) {
		const existing = await snapshotStore.readSnapshot(
			request.snapshot_ref,
		);
		environment = existing.environment;
		sessionLog = existing.sessionLog;
	}

	if (!environment || !sessionLog) {
		const bootstrapped = await bootstrapEnvironment(request, pi);
		environment = bootstrapped.environment;
		sessionLog = bootstrapped.sessionLog;
	}

	const prompt = renderPrompt(request.message_parts);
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

async function stepWorkflowStateActivity(
	request: any,
	snapshotStore: SnapshotStore,
) {
	const pi = await loadPiModule();
	const state = request.state;
	const command = request.command_json;
	const snapshotBundle = await snapshotStore.readSnapshot(
		state.snapshot_ref as PiWorkflowSnapshotRef,
	);
	const result = await pi.stepWorkflowState(
		snapshotBundle.workflowState,
		snapshotBundle.sessionLog,
		command,
	);
	const nextBundle: PiWorkflowSnapshotBundle = {
		environment: snapshotBundle.environment,
		sessionLog: requireObject(result.sessionLog ?? snapshotBundle.sessionLog, "sessionLog"),
		workflowState: requireObject(result.state, "state"),
		schemaVersion: SNAPSHOT_SCHEMA_VERSION,
	};
	const snapshotRef = await snapshotStore.writeSnapshot(state.session_id, nextBundle);
	const toolRequests = buildToolRequests(result.toolExecutionRequests);

	return {
		state: {
			session_id: state.session_id,
			message_id: state.message_id,
			attempt: state.attempt,
			snapshot_ref: snapshotRef,
		},
		next_action: requireString(result.nextAction, "nextAction"),
		events: buildBoundaryEvents(result, toolRequests),
		tool_execution_requests: toolRequests,
		prepared_provider_request: buildPreparedProviderRequest(
			result.preparedProviderRequest,
		),
		prepared_compaction_request: buildPreparedCompactionRequest(
			result.preparedCompactionRequest,
		),
		terminal_turn_result: buildTerminalTurnResult(result),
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
) {
	const agentHost = getAgentHostMetadata(runtimeMetadata);
	const managedResources = getManagedResources(agentHost);
	const resourceRoot = join(cwd, ".dari", "agent-resources");
	await mkdir(resourceRoot, { recursive: true });
	await writeFile(
		join(resourceRoot, "runtime-config.json"),
		JSON.stringify({
			executionBackend: agentHost?.execution_backend ?? "worker",
			toolProfile: {
				builtinTools:
					managedResources?.tool_profile?.builtin_tools ??
					["read", "bash", "edit", "write"],
			},
		}),
		"utf-8",
	);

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

function getAgentHostMetadata(
	runtimeMetadata: unknown,
): Record<string, any> | undefined {
	if (!runtimeMetadata || typeof runtimeMetadata !== "object") {
		return undefined;
	}
	const agentHost = (runtimeMetadata as Record<string, unknown>).agent_host;
	if (!agentHost || typeof agentHost !== "object") {
		return undefined;
	}
	return agentHost as Record<string, any>;
}

function getManagedResources(
	agentHostMetadata: Record<string, any> | undefined,
): Record<string, any> | undefined {
	const managedResources = agentHostMetadata?.managed_resources;
	if (!managedResources || typeof managedResources !== "object") {
		return undefined;
	}
	return managedResources;
}

function renderPrompt(messageParts: unknown): string {
	if (!Array.isArray(messageParts)) {
		throw new Error("Managed PI runtime message parts must be a list.");
	}
	const chunks: string[] = [];
	for (const part of messageParts) {
		if (!part || typeof part !== "object") {
			throw new Error("Managed PI runtime message parts must be objects.");
		}
		const typedPart = part as Record<string, unknown>;
		if (typedPart.type !== "text") {
			throw new Error(
				`Managed PI runtime currently supports only text inputs, got part type ${String(typedPart.type)}.`,
			);
		}
		if (typeof typedPart.text === "string" && typedPart.text.trim().length > 0) {
			chunks.push(typedPart.text.trim());
		}
	}
	return chunks.join("\n\n");
}

function applyManifestLlmConfig(
	environment: Record<string, unknown>,
	llmConfigJson: unknown,
) {
	const llm = parseManifestLlmConfig(llmConfigJson);
	if (!llm) {
		return;
	}
	const currentModel =
		environment.model &&
		typeof environment.model === "object" &&
		!Array.isArray(environment.model)
			? (environment.model as Record<string, unknown>)
			: {};
	environment.model = {
		...currentModel,
		provider: OPENAI_COMPATIBLE_PROVIDER,
		api: OPENAI_COMPATIBLE_API,
		id: llm.model,
		baseUrl: llm.base_url,
	};
}

function parseManifestLlmConfig(llmConfigJson: unknown): ManifestLlmConfig | null {
	if (
		!llmConfigJson ||
		typeof llmConfigJson !== "object" ||
		Array.isArray(llmConfigJson)
	) {
		return null;
	}
	const llmConfig = llmConfigJson as Record<string, unknown>;
	return {
		model: requireString(llmConfig.model, "llm.model"),
		base_url: requireString(llmConfig.base_url, "llm.base_url"),
		api_key_secret: requireString(llmConfig.api_key_secret, "llm.api_key_secret"),
	};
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

function buildToolRequests(payload: unknown) {
	const requests = requireArray(payload ?? [], "toolExecutionRequests");
	return requests.map((item) => {
		const request = requireObject(item, "toolExecutionRequest");
		return {
			tool_call_id: requireString(request.toolCallId, "toolCallId"),
			tool_name: requireString(request.toolName, "toolName"),
			raw_arguments: request.rawArguments ?? null,
			args: request.args ?? null,
		};
	});
}

function buildPreparedProviderRequest(payload: unknown) {
	if (!payload) {
		return null;
	}
	const request = requireObject(payload, "preparedProviderRequest");
	return {
		model_json: requireObject(request.model, "model"),
		context_json: requireObject(request.context, "context"),
		options_json: requireObject(request.options, "options"),
	};
}

function buildPreparedCompactionRequest(payload: unknown) {
	if (!payload) {
		return null;
	}
	const request = requireObject(payload, "preparedCompactionRequest");
	return {
		model_json: requireObject(request.model, "model"),
		context_json: requireObject(request.context, "context"),
		options_json: requireObject(request.options, "options"),
	};
}

function buildTerminalTurnResult(result: Record<string, unknown>) {
	const state = requireObject(result.state, "state");
	const terminalStatus = state.terminalStatus;
	if (terminalStatus !== "completed" && terminalStatus !== "failed") {
		return null;
	}

	const terminalMessages = requireArray(result.terminalMessages ?? [], "terminalMessages");
	const assistantMessage = findLastAssistantMessage(terminalMessages);
	if (terminalStatus === "completed") {
		const parts = extractTextOutputParts(assistantMessage);
		return {
			status: "completed",
			output: { parts },
			events: parts.map((part) => ({
				event_type: "message.output.delta",
				data: { type: "text_delta", text: part.text },
			})),
		};
	}

	return {
		status: "failed",
		output: { error: { message: extractErrorMessage(assistantMessage) } },
		events: [],
	};
}

function findLastAssistantMessage(messages: unknown[]) {
	for (let index = messages.length - 1; index >= 0; index -= 1) {
		const message = messages[index];
		if (message && typeof message === "object" && (message as any).role === "assistant") {
			return message as Record<string, unknown>;
		}
	}
	return null;
}

function extractTextOutputParts(assistantMessage: Record<string, unknown> | null) {
	if (!assistantMessage || !Array.isArray(assistantMessage.content)) {
		return [] as Array<{ type: "text"; text: string }>;
	}
	return assistantMessage.content.flatMap((item) => {
		if (
			item &&
			typeof item === "object" &&
			(item as any).type === "text" &&
			typeof (item as any).text === "string"
		) {
			return [{ type: "text" as const, text: String((item as any).text) }];
		}
		return [];
	});
}

function extractErrorMessage(
	assistantMessage: Record<string, unknown> | null,
): string {
	if (assistantMessage && typeof assistantMessage.errorMessage === "string") {
		return assistantMessage.errorMessage;
	}
	const parts = extractTextOutputParts(assistantMessage);
	if (parts.length > 0) {
		return parts[0].text;
	}
	return "Pi session execution failed.";
}

function buildBoundaryEvents(result: Record<string, unknown>, toolRequests: any[]) {
	const events: Array<{ event_type: string; data: Record<string, unknown> }> = [];
	for (const toolRequest of toolRequests) {
		events.push({
			event_type: "tool.call.prepared",
			data: {
				tool_call_id: toolRequest.tool_call_id,
				tool_name: toolRequest.tool_name,
				raw_arguments: toolRequest.raw_arguments,
				args: toolRequest.args,
			},
		});
	}

	for (const event of requireArray(result.coreEvents ?? [], "coreEvents")) {
		events.push(...normalizeCoreEvent(event));
	}
	for (const event of requireArray(result.sessionEvents ?? [], "sessionEvents")) {
		events.push(...normalizeSessionEvent(event));
	}
	for (const op of requireArray(result.sessionOps ?? [], "sessionOps")) {
		events.push(...normalizeSessionOp(op));
	}
	return events;
}

function normalizeCoreEvent(payload: unknown) {
	if (!payload || typeof payload !== "object") {
		return [];
	}
	const event = payload as Record<string, any>;
	const eventType = event.type;
	if (typeof eventType !== "string") {
		return [];
	}
	if (eventType === "turn_start") {
		return [{ event_type: "assistant.turn.start", data: {} }];
	}
	if (eventType === "turn_end") {
		return [
			{
				event_type: "assistant.turn.end",
				data: {
					message: event.message,
					tool_results: event.toolResults,
				},
			},
		];
	}
	if (eventType === "message_start") {
		return [
			{
				event_type: messageLifecycleEventType(event.message, "start"),
				data: { message: event.message },
			},
		];
	}
	if (eventType === "message_update") {
		const assistantEvent = event.assistantMessageEvent;
		if (
			assistantEvent &&
			typeof assistantEvent === "object" &&
			assistantEvent.type === "text_delta" &&
			typeof assistantEvent.delta === "string"
		) {
			return [
				{
					event_type: "message.output.delta",
					data: {
						type: "text_delta",
						text: assistantEvent.delta,
					},
				},
			];
		}
		if (
			assistantEvent &&
			typeof assistantEvent === "object" &&
			assistantEvent.type === "thinking_delta" &&
			typeof assistantEvent.delta === "string"
		) {
			return [
				{
					event_type: "assistant.thinking.delta",
					data: {
						type: "thinking_delta",
						text: assistantEvent.delta,
					},
				},
			];
		}
		return [
			{
				event_type: "assistant.message.update",
				data: {
					message: event.message,
					assistant_message_event: assistantEvent,
				},
			},
		];
	}
	if (eventType === "message_end") {
		return [
			{
				event_type: messageLifecycleEventType(event.message, "end"),
				data: { message: event.message },
			},
		];
	}
	if (eventType === "tool_execution_start") {
		return [
			{
				event_type: "tool.execution.start",
				data: {
					tool_call_id: event.toolCallId,
					tool_name: event.toolName,
					args: event.args,
				},
			},
		];
	}
	if (eventType === "tool_execution_update") {
		return [
			{
				event_type: "tool.execution.update",
				data: {
					tool_call_id: event.toolCallId,
					tool_name: event.toolName,
					args: event.args,
					partial_result: event.partialResult,
				},
			},
		];
	}
	if (eventType === "tool_execution_end") {
		return [
			{
				event_type: "tool.execution.end",
				data: {
					tool_call_id: event.toolCallId,
					tool_name: event.toolName,
					result: event.result,
					is_error: event.isError,
				},
			},
		];
	}
	return [{ event_type: `pi.core.${eventType}`, data: { raw: event } }];
}

function normalizeSessionEvent(payload: unknown) {
	if (!payload || typeof payload !== "object") {
		return [];
	}
	const event = payload as Record<string, any>;
	const eventType = event.type;
	if (typeof eventType !== "string") {
		return [];
	}
	const normalizedType =
		{
			queue_update: "session.queue.updated",
			compaction_start: "session.compaction.start",
			compaction_end: "session.compaction.end",
			auto_retry_start: "session.auto_retry.start",
			auto_retry_end: "session.auto_retry.end",
		}[eventType] ?? `pi.session.${eventType}`;
	return [{ event_type: normalizedType, data: normalizeEventPayload(event) }];
}

function normalizeSessionOp(payload: unknown) {
	if (!payload || typeof payload !== "object") {
		return [];
	}
	const op = payload as Record<string, any>;
	const opType = op.type;
	if (typeof opType !== "string") {
		return [];
	}
	if (opType === "append_message") {
		return [
			{
				event_type: sessionMessagePersistedEventType(op.message),
				data: { message: op.message },
			},
		];
	}
	if (opType === "append_custom_message") {
		return [
			{
				event_type: "session.custom_message.persisted",
				data: {
					custom_type: op.customType,
					content: op.content,
					display: op.display,
					details: op.details,
				},
			},
		];
	}
	if (opType === "append_compaction") {
		return [
			{
				event_type: "session.compaction.persisted",
				data: {
					summary: op.summary,
					first_kept_entry_id: op.firstKeptEntryId,
					tokens_before: op.tokensBefore,
					details: op.details,
					from_extension: op.fromExtension,
				},
			},
		];
	}
	return [{ event_type: `pi.session_op.${opType}`, data: { raw: op } }];
}

function normalizeEventPayload(payload: Record<string, any>) {
	const normalized = { ...payload };
	delete normalized.type;
	return normalized;
}

function messageLifecycleEventType(message: unknown, phase: "start" | "end") {
	const role = messageRole(message);
	if (role === "assistant") {
		return `assistant.message.${phase}`;
	}
	if (role === "toolResult") {
		return `tool.result.${phase}`;
	}
	if (role === "custom") {
		return `custom.message.${phase}`;
	}
	if (role === "user") {
		return `user.message.${phase}`;
	}
	return `message.${phase}`;
}

function sessionMessagePersistedEventType(message: unknown) {
	const role = messageRole(message);
	if (role === "custom") {
		return "session.custom_message.persisted";
	}
	if (role === "toolResult") {
		return "session.tool_result.persisted";
	}
	return "session.message.persisted";
}

function messageRole(message: unknown): string | null {
	if (!message || typeof message !== "object") {
		return null;
	}
	const role = (message as any).role;
	return typeof role === "string" ? role : null;
}

function requireObject(value: unknown, name: string): Record<string, any> {
	if (!value || typeof value !== "object" || Array.isArray(value)) {
		throw new Error(`${name} must be an object.`);
	}
	return value as Record<string, any>;
}

function requireArray(value: unknown, name: string): unknown[] {
	if (!Array.isArray(value)) {
		throw new Error(`${name} must be an array.`);
	}
	return value;
}

function requireString(value: unknown, name: string): string {
	if (typeof value !== "string" || value.length === 0) {
		throw new Error(`${name} must be a non-empty string.`);
	}
	return value;
}

let cachedPiModule: Promise<any> | undefined;

async function loadPiModule() {
	if (!cachedPiModule) {
		cachedPiModule = import("@mupt-ai/pi-coding-agent").then((module) => {
			assertFunction(module, "captureWorkflowEnvironmentSnapshot");
			assertFunction(module, "captureSessionLogSnapshot");
			assertFunction(module, "initializeWorkflowState");
			assertFunction(module, "stepWorkflowState");
			if (!module.SessionManager || typeof module.SessionManager.inMemory !== "function") {
				throw new Error("Pi SDK SessionManager.inMemory() is not available.");
			}
			return module;
		});
	}
	return cachedPiModule;
}

function assertFunction(module: Record<string, unknown>, name: string) {
	if (typeof module[name] !== "function") {
		throw new Error(`Pi SDK export ${name} is not available.`);
	}
}

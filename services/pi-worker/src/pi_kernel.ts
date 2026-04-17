import { randomUUID } from "node:crypto";
import { access, mkdtemp, mkdir, rename, rm, writeFile } from "node:fs/promises";
import { tmpdir } from "node:os";
import { basename, dirname, isAbsolute, join, resolve } from "node:path";
import { gunzipSync } from "node:zlib";

import { getModel } from "@mariozechner/pi-ai";

import { createAgentHostSessionStepRuntime } from "./agent_host_runtime.ts";
import {
	buildManagedRuntimeConfigPayload,
	getAgentHostMetadata,
	getManagedResources,
} from "./managed_runtime_config.ts";
import type {
	PiWorkflowSnapshotBundle,
	PiWorkflowSnapshotRef,
	SnapshotStore,
} from "./snapshot_store.ts";

const SNAPSHOT_SCHEMA_VERSION = 1;
const OPENAI_COMPATIBLE_PROVIDER = "openai";
const OPENAI_COMPATIBLE_API = "openai-responses";
const PROJECTED_READY_MARKER = ".ready";
const PROJECTED_LOCK_TIMEOUT_MS = 10_000;
const PROJECTED_LOCK_POLL_MS = 50;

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
	manifest_json?: unknown;
	llm_config_json?: unknown;
	projected_skills_archive_base64?: string | null;
	projected_skills_root?: string | null;
	managed_custom_tools?: unknown;
	snapshot_ref?: PiWorkflowSnapshotRef | null;
};

type PiWorkflowBootstrapContent =
	| {
			type: "text";
			text: string;
	  }
	| {
			type: "image";
			mimeType: string;
			bucket: string;
			storageKey: string;
			fileId: string;
	  };

type PiWorkflowBootstrapMessage = {
	role: "user";
	content: PiWorkflowBootstrapContent[];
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

async function materializeProjectedSkills(
	manifestJson: unknown,
	projectedSkillsArchiveBase64: string | null,
	projectedSkillsRoot: string | null,
) {
	const skillPaths = buildProjectedSkillPaths(manifestJson, projectedSkillsRoot);
	if (skillPaths.length === 0) {
		return [];
	}
	if (!projectedSkillsArchiveBase64 || !projectedSkillsRoot) {
		throw new Error(
			"Projected skills require projected_skills_archive_base64 and projected_skills_root.",
		);
	}
	await extractProjectedSkillsArchiveAtomically(
		projectedSkillsArchiveBase64,
		projectedSkillsRoot,
	);
	return skillPaths;
}

function buildProjectedSkillPaths(
	manifestJson: unknown,
	projectedSkillsRoot: string | null,
) {
	if (!manifestJson || typeof manifestJson !== "object") {
		return [] as string[];
	}
	const manifest = requireObject(manifestJson, "manifest_json");
	const skills = manifest.skills;
	if (!Array.isArray(skills) || skills.length === 0) {
		return [] as string[];
	}
	if (!projectedSkillsRoot) {
		throw new Error("Manifest skills require projected_skills_root.");
	}
	if (!isAbsolute(projectedSkillsRoot)) {
		throw new Error("projected_skills_root must be an absolute path.");
	}
	const normalized: string[] = [];
	for (const item of skills) {
		const skill = requireObject(item, "manifest_skill");
		const skillFile = normalizeSkillFilePath(skill.skill_file);
		const fullPath = resolve(projectedSkillsRoot, skillFile);
		if (!normalized.includes(fullPath)) {
			normalized.push(fullPath);
		}
	}
	return normalized;
}

async function extractProjectedSkillsArchiveAtomically(
	projectedSkillsArchiveBase64: string,
	projectedSkillsRoot: string,
) {
	if (!isAbsolute(projectedSkillsRoot)) {
		throw new Error("projected_skills_root must be an absolute path.");
	}
	const readyMarker = join(projectedSkillsRoot, PROJECTED_READY_MARKER);
	if (await pathExists(readyMarker)) {
		return;
	}
	const parentDir = dirname(projectedSkillsRoot);
	await mkdir(parentDir, { recursive: true });
	const lockDir = join(parentDir, `.${basename(projectedSkillsRoot)}.lock`);
	const deadline = Date.now() + PROJECTED_LOCK_TIMEOUT_MS;
	while (true) {
		try {
			await mkdir(lockDir);
			break;
		} catch (error) {
			if ((error as NodeJS.ErrnoException).code !== "EEXIST") {
				throw error;
			}
			if (await pathExists(readyMarker)) {
				return;
			}
			if (Date.now() >= deadline) {
				throw new Error(
					`Timed out waiting to materialize projected skills at ${projectedSkillsRoot}.`,
				);
			}
			await sleep(PROJECTED_LOCK_POLL_MS);
		}
	}

	const tempRoot = join(
		parentDir,
		`.${basename(projectedSkillsRoot)}.tmp-${randomUUID()}`,
	);
	try {
		if (await pathExists(readyMarker)) {
			return;
		}
		await rm(tempRoot, { recursive: true, force: true });
		await mkdir(tempRoot, { recursive: true });
		await extractProjectedSkillsArchive(projectedSkillsArchiveBase64, tempRoot);
		await writeFile(join(tempRoot, PROJECTED_READY_MARKER), "ok\n", "utf-8");
		await rm(projectedSkillsRoot, { recursive: true, force: true });
		await rename(tempRoot, projectedSkillsRoot);
	} finally {
		await rm(tempRoot, { recursive: true, force: true });
		await rm(lockDir, { recursive: true, force: true });
	}
}

async function extractProjectedSkillsArchive(
	projectedSkillsArchiveBase64: string,
	targetRoot: string,
) {
	const gzipBytes = decodeBase64(projectedSkillsArchiveBase64);
	const tarBytes = gunzipSync(gzipBytes);
	const resolvedTarget = resolve(targetRoot);
	let offset = 0;
	while (offset + 512 <= tarBytes.length) {
		const header = tarBytes.subarray(offset, offset + 512);
		if (isZeroBlock(header)) {
			break;
		}
		const typeFlag = String.fromCharCode(header[156] || 0);
		const memberPath = normalizeTarMemberPath(
			buildTarMemberPath(header),
			typeFlag,
		);
		const size = parseTarOctal(header.subarray(124, 136), "size");
		const destination = resolve(resolvedTarget, memberPath);
		if (!isWithinRoot(resolvedTarget, destination)) {
			throw new Error(
				`Archive member ${JSON.stringify(memberPath)} would extract outside the target.`,
			);
		}

		const dataStart = offset + 512;
		const dataEnd = dataStart + size;
		if (dataEnd > tarBytes.length) {
			throw new Error(
				`Archive member ${JSON.stringify(memberPath)} overflowed the tar payload.`,
			);
		}
		if (typeFlag === "5") {
			await mkdir(destination, { recursive: true });
		} else {
			await mkdir(dirname(destination), { recursive: true });
			await writeFile(destination, tarBytes.subarray(dataStart, dataEnd));
		}
		offset = dataStart + Math.ceil(size / 512) * 512;
	}
}

function buildTarMemberPath(header: Buffer) {
	const name = readTarString(header.subarray(0, 100));
	const prefix = readTarString(header.subarray(345, 500));
	const combined = prefix ? `${prefix}/${name}` : name;
	if (!combined) {
		throw new Error("Projected skills archive contained an empty member name.");
	}
	return combined;
}

function normalizeTarMemberPath(memberPath: string, typeFlag: string) {
	const normalizedPath =
		typeFlag === "5" ? memberPath.replace(/\/+$/, "") : memberPath;
	if (
		!normalizedPath ||
		normalizedPath.startsWith("/") ||
		normalizedPath
			.split("/")
			.some((part) => part === ".." || part === "" || part === ".")
	) {
		throw new Error(
			`Invalid archive member path ${JSON.stringify(memberPath)}.`,
		);
	}
	if (!["", "\0", "0", "5"].includes(typeFlag)) {
		throw new Error(
			`Archive member ${JSON.stringify(memberPath)} must be a regular file or directory.`,
		);
	}
	return normalizedPath;
}

function normalizeSkillFilePath(value: unknown) {
	const skillFile = requireString(value, "skill_file");
	if (skillFile.startsWith("/")) {
		throw new Error("manifest skill_file must be relative.");
	}
	const parts = skillFile.split("/");
	if (parts.some((part) => part === "" || part === "." || part === "..")) {
		throw new Error("manifest skill_file must not contain '.', '..', or empty segments.");
	}
	if (parts.at(-1) !== "SKILL.md") {
		throw new Error("manifest skill_file must point to SKILL.md.");
	}
	return skillFile;
}

function readTarString(bytes: Buffer) {
	const terminator = bytes.indexOf(0);
	const content = terminator >= 0 ? bytes.subarray(0, terminator) : bytes;
	return content.toString("utf-8").trim();
}

function parseTarOctal(bytes: Buffer, label: string) {
	const raw = readTarString(bytes).replace(/\0/g, "").trim();
	if (!raw) {
		return 0;
	}
	const parsed = Number.parseInt(raw, 8);
	if (!Number.isFinite(parsed) || parsed < 0) {
		throw new Error(`Invalid tar ${label} field.`);
	}
	return parsed;
}

function isZeroBlock(bytes: Buffer) {
	return bytes.every((value) => value === 0);
}

function isWithinRoot(root: string, candidate: string) {
	return candidate === root || candidate.startsWith(`${root}/`);
}

async function pathExists(path: string) {
	try {
		await access(path);
		return true;
	} catch {
		return false;
	}
}

async function sleep(ms: number) {
	await new Promise((resolvePromise) => {
		setTimeout(resolvePromise, ms);
	});
}

function decodeBase64(value: string) {
	if (!/^[A-Za-z0-9+/=\s]+$/.test(value)) {
		throw new Error("projected_skills_archive_base64 must be valid base64.");
	}
	return Buffer.from(value, "base64");
}

export function buildInitialWorkflowInput(
	messageParts: unknown,
	environment: Record<string, unknown>,
): PiWorkflowBootstrapMessage[] {
	if (!Array.isArray(messageParts)) {
		throw new Error("Managed PI runtime message parts must be a list.");
	}
	const content: PiWorkflowBootstrapContent[] = [];
	const supportsImages = modelSupportsImageInput(environment.model);
	for (const part of messageParts) {
		const typedPart = requireObject(part, "messagePart");
		switch (typedPart.type) {
			case "text":
				if (typeof typedPart.text === "string" && typedPart.text.length > 0) {
					content.push({ type: "text", text: typedPart.text });
				}
				break;
			case "file":
				content.push({
					type: "text",
					text: renderAttachmentReference(typedPart, "file"),
				});
				break;
			case "image":
				if (!supportsImages) {
					throw new Error(
						`Managed PI runtime model ${resolveModelId(environment.model) ?? "unknown"} does not support image input.`,
					);
				}
				content.push({
					type: "text",
					text: renderAttachmentReference(typedPart, "image"),
				});
				content.push({
					type: "image",
					mimeType: requireString(typedPart.mimeType, "messagePart.mimeType"),
					bucket: requireString(typedPart.bucket, "messagePart.bucket"),
					storageKey: requireString(
						typedPart.storage_key,
						"messagePart.storage_key",
					),
					fileId: requireString(typedPart.file_id, "messagePart.file_id"),
				});
				break;
			default:
				throw new Error(
					`Managed PI runtime does not support part type ${String(typedPart.type)}.`,
				);
		}
	}
	if (content.length === 0) {
		content.push({ type: "text", text: "" });
	}
	return [{ role: "user", content }];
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
	const resolvedModel = getModel(OPENAI_COMPATIBLE_PROVIDER, llm.model);
	environment.model = {
		...(resolvedModel ? { ...resolvedModel } : currentModel),
		input:
			resolvedModel?.input ??
			(typeof currentModel.id === "string" &&
			currentModel.id === llm.model &&
			Array.isArray(currentModel.input)
				? currentModel.input
				: ["text"]),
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

function optionalString(value: unknown): string | null {
	return typeof value === "string" && value.length > 0 ? value : null;
}

function optionalInteger(value: unknown): number | null {
	return Number.isInteger(value) ? Number(value) : null;
}

function requireRelativeWorkspacePath(value: unknown): string {
	const path = requireString(value, "messagePart.workspace_path");
	const segments = path.split("/");
	if (path.startsWith("/") || segments.some((segment) => segment === "" || segment === "..")) {
		throw new Error("messagePart.workspace_path must stay within the workspace.");
	}
	return path;
}

function renderAttachmentReference(
	part: Record<string, unknown>,
	kind: "file" | "image",
): string {
	const fileId = requireString(part.file_id, "messagePart.file_id");
	const filename = requireString(part.filename, "messagePart.filename");
	const workspacePath = requireRelativeWorkspacePath(part.workspace_path);
	const contentType = optionalString(part.content_type);
	const sizeBytes = optionalInteger(part.size_bytes);
	const lines = [
		kind === "image"
			? "Attached image available in the workspace."
			: "Attached file available in the workspace.",
		`file_id: ${fileId}`,
		`filename: ${filename}`,
		`workspace_path: ${workspacePath}`,
	];
	if (contentType) {
		lines.push(`content_type: ${contentType}`);
	}
	if (sizeBytes !== null) {
		lines.push(`size_bytes: ${sizeBytes}`);
	}
	if (kind === "image") {
		lines.push("This image is also included as native image input.");
	}
	return lines.join("\n");
}

function modelSupportsImageInput(model: unknown): boolean {
	if (!model || typeof model !== "object" || Array.isArray(model)) {
		return false;
	}
	const input = (model as Record<string, unknown>).input;
	return Array.isArray(input) && input.includes("image");
}

function resolveModelId(model: unknown): string | null {
	if (!model || typeof model !== "object" || Array.isArray(model)) {
		return null;
	}
	const id = (model as Record<string, unknown>).id;
	return typeof id === "string" && id.length > 0 ? id : null;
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

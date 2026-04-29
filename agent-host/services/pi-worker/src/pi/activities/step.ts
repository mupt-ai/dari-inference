import type {
	PiWorkflowSnapshotBundle,
	PiWorkflowSnapshotRef,
	SnapshotStore,
} from "../../snapshot_store.ts";
import { buildBoundaryEvents } from "../events.ts";
import { SNAPSHOT_SCHEMA_VERSION } from "../internal.ts";
import { loadPiModule } from "../pi_module.ts";
import {
	StepRequestSchema,
	StepResultSchema,
	type StepResult,
	type ToolExecutionRequest,
} from "../schemas.ts";

export async function stepWorkflowState(
	rawRequest: unknown,
	snapshotStore: SnapshotStore,
	providedPi?: any,
) {
	const request = StepRequestSchema.parse(rawRequest);
	const pi = providedPi ?? (await loadPiModule());
	const { state, command_json: command } = request;
	const snapshotBundle = await snapshotStore.readSnapshot(
		state.snapshot_ref as PiWorkflowSnapshotRef,
	);
	const rawResult = await pi.stepSessionWorkflowState(
		snapshotBundle.workflowState,
		snapshotBundle.environment,
		snapshotBundle.sessionLog,
		command,
	);
	const result = StepResultSchema.parse(rawResult);
	const carriedTerminalMessages = Array.isArray(
		(snapshotBundle as PiWorkflowSnapshotBundle).lastTerminalMessages,
	)
		? ((snapshotBundle as PiWorkflowSnapshotBundle).lastTerminalMessages as unknown[])
		: undefined;
	const effectiveTerminalMessages =
		result.terminalMessages && result.terminalMessages.length > 0
			? result.terminalMessages
			: (carriedTerminalMessages ?? result.terminalMessages);
	const nextBundle: PiWorkflowSnapshotBundle = {
		environment: snapshotBundle.environment,
		sessionLog: result.sessionLog ?? snapshotBundle.sessionLog,
		workflowState: result.state,
		schemaVersion: SNAPSHOT_SCHEMA_VERSION,
		lastTerminalMessages:
			result.terminalMessages && result.terminalMessages.length > 0
				? result.terminalMessages
				: carriedTerminalMessages,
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
		next_action: result.nextAction,
		events: buildBoundaryEvents(result, toolRequests),
		tool_execution_requests: toolRequests,
		prepared_provider_request: buildPreparedRequest(result.providerRequest ?? result.preparedProviderRequest),
		prepared_compaction_request: buildPreparedRequest(result.preparedCompactionRequest),
		terminal_turn_result: buildTerminalTurnResult(result, effectiveTerminalMessages),
	};
}

function buildToolRequests(requests: ToolExecutionRequest[]) {
	return requests.map((request) => ({
		tool_call_id: request.toolCallId,
		tool_name: request.toolName,
		raw_arguments: request.rawArguments ?? null,
		args: request.args ?? null,
	}));
}

function buildPreparedRequest(
	payload: StepResult["preparedProviderRequest"],
) {
	if (!payload) {
		return null;
	}
	return {
		model_json: buildProviderModel(payload.model),
		context_json: payload.context,
		options_json: payload.options,
	};
}

function buildProviderModel(model: Record<string, unknown>) {
	const compact: Record<string, unknown> = {};
	copyIfPresent(compact, model, "id");
	copyIfPresent(compact, model, "name");
	copyIfPresent(compact, model, "provider");
	copyIfPresent(compact, model, "api");
	copyIfPresent(compact, model, "baseUrl");
	copyIfPresent(compact, model, "reasoning");
	copyIfPresent(compact, model, "input");
	copyIfPresent(compact, model, "cost");
	copyIfPresent(compact, model, "contextWindow");
	copyIfPresent(compact, model, "maxTokens");
	copyIfPresent(compact, model, "compat");
	copyIfPresent(compact, model, "headers");
	return compact;
}

function copyIfPresent(
	target: Record<string, unknown>,
	source: Record<string, unknown>,
	key: string,
) {
	if (Object.prototype.hasOwnProperty.call(source, key)) {
		target[key] = source[key];
	}
}

type OutputPart =
	| { type: "text"; text: string }
	| {
			type: "tool_call";
			id: string;
			name: string;
			arguments: Record<string, unknown>;
	  }
	| {
			type: "tool_result";
			tool_call_id: string;
			tool_name: string;
			content: unknown;
			is_error: boolean;
	  };

function buildTerminalTurnResult(result: StepResult, terminalMessages: unknown[] | undefined) {
	const terminalStatus =
		result.state.terminalStatus === "completed" || result.state.terminalStatus === "failed"
			? result.state.terminalStatus
			: result.nextAction;
	if (terminalStatus !== "completed" && terminalStatus !== "failed") {
		return null;
	}

	const messages = terminalMessages ?? [];
	const parts = extractTurnOutputParts(messages);
	if (terminalStatus === "completed") {
		return {
			status: "completed",
			output: { parts },
			events: parts.flatMap((part) =>
				part.type === "text"
					? [
							{
								event_type: "message.output.delta",
								data: { type: "text_delta", text: part.text },
							},
						]
					: [],
			),
		};
	}

	const errorAssistantMessage = findLastErrorAssistantMessage(messages);
	const error = extractErrorDetails(errorAssistantMessage);
	const output: Record<string, unknown> = { error };
	if (parts.length > 0) {
		output.parts = parts;
	}
	return {
		status: "failed",
		output,
		events: [],
	};
}

function extractTurnOutputParts(messages: unknown[]): OutputPart[] {
	const parts: OutputPart[] = [];
	for (const message of messages) {
		if (!message || typeof message !== "object") continue;
		const role = (message as any).role;
		if (role === "assistant") {
			parts.push(...extractAssistantParts(message as Record<string, unknown>));
		} else if (role === "toolResult") {
			const toolResult = extractToolResultPart(message as Record<string, unknown>);
			if (toolResult) parts.push(toolResult);
		}
	}
	return parts;
}

function extractAssistantParts(assistantMessage: Record<string, unknown>): OutputPart[] {
	const content = assistantMessage.content;
	if (!Array.isArray(content)) return [];
	return content.flatMap((item): OutputPart[] => {
		if (!item || typeof item !== "object") return [];
		const entry = item as Record<string, unknown>;
		if (entry.type === "text" && typeof entry.text === "string") {
			return [{ type: "text", text: entry.text }];
		}
		if (entry.type === "toolCall" && typeof entry.id === "string" && typeof entry.name === "string") {
			const args =
				entry.arguments && typeof entry.arguments === "object"
					? (entry.arguments as Record<string, unknown>)
					: {};
			return [{ type: "tool_call", id: entry.id, name: entry.name, arguments: args }];
		}
		return [];
	});
}

function extractToolResultPart(message: Record<string, unknown>): OutputPart | null {
	const toolCallId = message.toolCallId;
	const toolName = message.toolName;
	if (typeof toolCallId !== "string" || typeof toolName !== "string") {
		return null;
	}
	return {
		type: "tool_result",
		tool_call_id: toolCallId,
		tool_name: toolName,
		content: message.content,
		is_error: Boolean(message.isError),
	};
}

function findLastErrorAssistantMessage(messages: unknown[]) {
	for (let index = messages.length - 1; index >= 0; index -= 1) {
		const message = messages[index];
		if (!message || typeof message !== "object") continue;
		if ((message as any).role !== "assistant") continue;
		const candidate = message as Record<string, unknown>;
		if (
			typeof candidate.errorMessage === "string" ||
			candidate.stopReason === "error" ||
			candidate.stopReason === "aborted"
		) {
			return candidate;
		}
	}
	for (let index = messages.length - 1; index >= 0; index -= 1) {
		const message = messages[index];
		if (message && typeof message === "object" && (message as any).role === "assistant") {
			return message as Record<string, unknown>;
		}
	}
	return null;
}

function extractErrorDetails(
	assistantMessage: Record<string, unknown> | null,
): Record<string, unknown> {
	const details: Record<string, unknown> = {
		message: extractErrorMessage(assistantMessage),
	};
	if (!assistantMessage) return details;
	if (typeof assistantMessage.provider === "string") {
		details.provider = assistantMessage.provider;
	}
	if (typeof assistantMessage.api === "string") {
		details.api = assistantMessage.api;
	}
	if (typeof assistantMessage.model === "string") {
		details.model = assistantMessage.model;
	}
	if (typeof assistantMessage.stopReason === "string") {
		details.stop_reason = assistantMessage.stopReason;
	}
	const statusCode = parseStatusCode(assistantMessage.errorMessage);
	if (statusCode !== null) {
		details.status_code = statusCode;
	}
	return details;
}

function extractErrorMessage(
	assistantMessage: Record<string, unknown> | null,
): string {
	if (assistantMessage && typeof assistantMessage.errorMessage === "string") {
		return assistantMessage.errorMessage;
	}
	if (assistantMessage && Array.isArray(assistantMessage.content)) {
		for (const item of assistantMessage.content) {
			if (
				item &&
				typeof item === "object" &&
				(item as any).type === "text" &&
				typeof (item as any).text === "string"
			) {
				return String((item as any).text);
			}
		}
	}
	return "Pi session execution failed.";
}

function parseStatusCode(errorMessage: unknown): number | null {
	if (typeof errorMessage !== "string") return null;
	const match = errorMessage.match(/\b(?:with|status(?:\s*code)?)\s+(\d{3})\b/i);
	if (!match) return null;
	const code = Number.parseInt(match[1], 10);
	return Number.isFinite(code) ? code : null;
}

import type {
	PiWorkflowSnapshotBundle,
	PiWorkflowSnapshotRef,
	SnapshotStore,
} from "../../snapshot_store.ts";
import { buildBoundaryEvents } from "../events.ts";
import {
	SNAPSHOT_SCHEMA_VERSION,
	requireArray,
	requireObject,
	requireString,
} from "../internal.ts";
import { loadPiModule } from "../pi_module.ts";
import { StepRequestSchema } from "../schemas.ts";

export async function stepWorkflowState(
	rawRequest: unknown,
	snapshotStore: SnapshotStore,
) {
	const request = StepRequestSchema.parse(rawRequest);
	const pi = await loadPiModule();
	const { state, command_json: command } = request;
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

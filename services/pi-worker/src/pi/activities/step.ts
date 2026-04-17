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
	const rawResult = await pi.stepWorkflowState(
		snapshotBundle.workflowState,
		snapshotBundle.sessionLog,
		command,
	);
	const result = StepResultSchema.parse(rawResult);
	const nextBundle: PiWorkflowSnapshotBundle = {
		environment: snapshotBundle.environment,
		sessionLog: result.sessionLog ?? snapshotBundle.sessionLog,
		workflowState: result.state,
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
		next_action: result.nextAction,
		events: buildBoundaryEvents(result, toolRequests),
		tool_execution_requests: toolRequests,
		prepared_provider_request: buildPreparedRequest(result.preparedProviderRequest),
		prepared_compaction_request: buildPreparedRequest(result.preparedCompactionRequest),
		terminal_turn_result: buildTerminalTurnResult(result),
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
		model_json: payload.model,
		context_json: payload.context,
		options_json: payload.options,
	};
}

function buildTerminalTurnResult(result: StepResult) {
	const terminalStatus = result.state.terminalStatus;
	if (terminalStatus !== "completed" && terminalStatus !== "failed") {
		return null;
	}

	const assistantMessage = findLastAssistantMessage(result.terminalMessages);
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

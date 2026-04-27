import { proxyActivities } from "@temporalio/workflow";

import type {
	PiWorkflowSnapshotRef,
} from "../../snapshot_store.ts";

const DIRECT_COMMAND_ACTIONS = new Set([
	"prepare_prompt",
	"prepare_provider_request",
	"prepare_tool_call",
	"prepare_compaction",
	"run_assistant_turn",
	"prepare_tool_calls",
	"finalize_turn",
	"run_post_turn",
	"run_compaction",
]);

type PreparedSessionExecution = {
	session_id: string;
	message_id: string;
	attempt: number;
	version_id: string;
	message_parts: unknown[];
	version_runtime_metadata_json?: Record<string, unknown> | null;
	session_sandbox_id?: string | null;
	snapshot_ref?: PiWorkflowSnapshotRef | null;
	llm_config_json?: Record<string, unknown> | null;
	managed_skills?: unknown[];
	managed_custom_tools?: unknown[];
	organization_id?: string | null;
	created_by_user_id?: string | null;
};

type PiLoopWorkflowInput = {
	prepared: PreparedSessionExecution;
	activity_task_queue: string;
};

type PiWorkflowKernelState = {
	session_id: string;
	message_id: string;
	attempt: number;
	snapshot_ref: PiWorkflowSnapshotRef;
};

type InitializeResult = {
	state: PiWorkflowKernelState;
	next_command_json: Record<string, unknown>;
};

type ToolExecutionRequest = {
	tool_call_id: string;
	tool_name: string;
	raw_arguments: unknown;
	args: unknown;
};

type PreparedRequest = {
	model_json: Record<string, unknown>;
	context_json: Record<string, unknown>;
	options_json: Record<string, unknown>;
};

type SessionTurnResult = {
	status: string;
	output?: Record<string, unknown> | null;
	events?: unknown[];
};

type StepResult = {
	state: PiWorkflowKernelState;
	next_action: string;
	tool_execution_requests?: ToolExecutionRequest[];
	prepared_provider_request?: PreparedRequest | null;
	prepared_compaction_request?: PreparedRequest | null;
	terminal_turn_result?: SessionTurnResult | null;
};

type CompletedToolCall = {
	tool_call_id: string;
	result: unknown;
	is_error: boolean;
};

type ProviderCallResult = {
	kind: "assistant_events" | "raw_result";
	events?: { event_json: Record<string, unknown> }[];
	result_json?: unknown;
};

const piActivities = proxyActivities<{
	pi_loop_initialize(request: unknown): Promise<InitializeResult>;
	pi_loop_step(request: unknown): Promise<StepResult>;
}>({
	startToCloseTimeout: "30 minutes",
	scheduleToCloseTimeout: "30 minutes",
});

export async function piLoopWorkflow(input: PiLoopWorkflowInput): Promise<SessionTurnResult> {
	const hostActivities = proxyActivities<{
		run_tool_call(prepared: PreparedSessionExecution, request: ToolExecutionRequest): Promise<CompletedToolCall>;
		run_provider_call(sessionId: string, request: Record<string, unknown>): Promise<ProviderCallResult>;
	}>({
		taskQueue: input.activity_task_queue,
		startToCloseTimeout: "30 minutes",
		scheduleToCloseTimeout: "30 minutes",
		retry: { maximumAttempts: 1 },
	});

	const initialized = await piActivities.pi_loop_initialize(buildInitializeRequest(input.prepared));
	let kernelState = initialized.state;
	let nextCommand = initialized.next_command_json;
	let pendingToolRequests: ToolExecutionRequest[] = [];

	while (true) {
		const stepResult = await piActivities.pi_loop_step({
			state: kernelState,
			command_json: nextCommand,
		});
		kernelState = stepResult.state;

		if (stepResult.tool_execution_requests && stepResult.tool_execution_requests.length > 0) {
			pendingToolRequests = stepResult.tool_execution_requests;
		} else if (stepResult.next_action !== "complete_tool_call") {
			pendingToolRequests = [];
		}

		const nextAction = stepResult.next_action;
		if (DIRECT_COMMAND_ACTIONS.has(nextAction)) {
			nextCommand = { type: nextAction };
			continue;
		}

		if (nextAction === "complete_provider_response") {
			if (!stepResult.prepared_provider_request) {
				throw new Error("PI loop is awaiting a provider response with no prepared request.");
			}
			const result = await hostActivities.run_provider_call(
				input.prepared.session_id,
				buildProviderCallRequest("provider", stepResult.prepared_provider_request),
			);
			if (result.kind !== "assistant_events") {
				throw new Error(`Provider response returned unsupported result kind ${result.kind}.`);
			}
			nextCommand = {
				type: "complete_provider_response",
				events: (result.events ?? []).map((event) => event.event_json),
			};
			continue;
		}

		if (nextAction === "complete_tool_call") {
			if (pendingToolRequests.length === 0) {
				throw new Error("PI loop is awaiting a tool result with no prepared request.");
			}
			const [request, ...remaining] = pendingToolRequests;
			const completed = await hostActivities.run_tool_call(input.prepared, request);
			pendingToolRequests = remaining;
			nextCommand = {
				type: "complete_tool_call",
				toolCallId: completed.tool_call_id,
				result: completed.result,
				isError: completed.is_error,
			};
			continue;
		}

		if (nextAction === "complete_compaction") {
			if (!stepResult.prepared_compaction_request) {
				throw new Error("PI loop is awaiting a compaction result with no prepared request.");
			}
			const result = await hostActivities.run_provider_call(
				input.prepared.session_id,
				buildProviderCallRequest("compaction", stepResult.prepared_compaction_request),
			);
			if (result.kind !== "raw_result") {
				throw new Error(`Compaction returned unsupported result kind ${result.kind}.`);
			}
			nextCommand = {
				type: "complete_compaction",
				result: result.result_json,
			};
			continue;
		}

		if (nextAction === "completed" || nextAction === "failed") {
			if (!stepResult.terminal_turn_result) {
				throw new Error("PI loop reached a terminal action without a terminal result.");
			}
			return stepResult.terminal_turn_result;
		}

		throw new Error(`Unsupported PI loop next action ${nextAction}.`);
	}
}

function buildInitializeRequest(prepared: PreparedSessionExecution) {
	return {
		session_id: prepared.session_id,
		message_id: prepared.message_id,
		attempt: prepared.attempt,
		message_parts: prepared.message_parts,
		version_runtime_metadata_json: prepared.version_runtime_metadata_json ?? null,
		snapshot_ref: null,
		llm_config_json: prepared.llm_config_json ?? null,
		managed_skills: prepared.managed_skills ?? [],
		managed_custom_tools: prepared.managed_custom_tools ?? [],
	};
}

function buildProviderCallRequest(kind: "provider" | "compaction", request: PreparedRequest) {
	return {
		kind,
		model_json: request.model_json,
		context_json: request.context_json,
		options_json: request.options_json,
	};
}

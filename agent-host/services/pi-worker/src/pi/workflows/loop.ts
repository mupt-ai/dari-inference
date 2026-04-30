import { proxyActivities } from "@temporalio/workflow";

import type {
	PiCompletedToolCall,
	PiLoopInitializeResult,
	PiLoopPreparedTurn,
	PiLoopStepResult,
	PiLoopWorkflowInput,
	PiPreparedProviderRequest,
	PiProviderCallKind,
	PiProviderCallRequest,
	PiProviderCallResult,
	PiProviderCost,
	PiWorkflowSnapshotRef,
	PiToolExecutionRequest,
	SessionTurnResult,
} from "../contracts.ts";

const DIRECT_COMMAND_ACTIONS = new Set([
	"prepare_prompt",
	"run_assistant_turn",
	"prepare_provider_request",
	"prepare_tool_calls",
	"finalize_turn",
	"run_post_turn",
	"run_compaction",
]);

export async function piLoopWorkflow(input: PiLoopWorkflowInput): Promise<SessionTurnResult> {
	const piActivities = proxyActivities<{
		pi_loop_initialize(request: unknown): Promise<PiLoopInitializeResult>;
		pi_loop_step(request: unknown): Promise<PiLoopStepResult>;
	}>({
		taskQueue: input.activity_task_queue,
		startToCloseTimeout: "30 minutes",
		scheduleToCloseTimeout: "30 minutes",
		retry: { maximumAttempts: 1 },
	});
	const providerActivities = proxyActivities<{
		run_provider_call(
			sessionId: string,
			messageId: string,
			request: PiProviderCallRequest,
		): Promise<PiProviderCallResult>;
	}>({
		startToCloseTimeout: "30 minutes",
		scheduleToCloseTimeout: "30 minutes",
		retry: { maximumAttempts: 1 },
	});
	const hostActivities = proxyActivities<{
		run_tool_call(
			sessionId: string,
			messageId: string,
			request: PiToolExecutionRequest,
		): Promise<PiCompletedToolCall>;
	}>({
		taskQueue: input.activity_task_queue,
		startToCloseTimeout: "30 minutes",
		scheduleToCloseTimeout: "30 minutes",
		retry: { maximumAttempts: 1 },
	});
	const progressActivities = proxyActivities<{
		persist_pi_kernel_progress(
			sessionId: string,
			messageId: string,
			snapshotRef: PiWorkflowSnapshotRef,
			events: unknown[],
		): Promise<void>;
	}>({
		taskQueue: input.activity_task_queue,
		startToCloseTimeout: "30 seconds",
		scheduleToCloseTimeout: "1 minute",
	});
	const costActivities = proxyActivities<{
		record_provider_cost(
			sessionId: string,
			messageId: string,
			cost: PiProviderCost,
		): Promise<void>;
	}>({
		taskQueue: input.activity_task_queue,
		startToCloseTimeout: "30 seconds",
		scheduleToCloseTimeout: "2 minutes",
	});

	const initialized = await piActivities.pi_loop_initialize(buildInitializeRequest(input.prepared));
	let kernelState = initialized.state;
	let nextCommand = initialized.next_command_json;
	let pendingToolRequests: PiToolExecutionRequest[] = [];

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

		await progressActivities.persist_pi_kernel_progress(
			input.prepared.session_id,
			input.prepared.message_id,
			stepResult.state.snapshot_ref,
			stepResult.events ?? [],
		);

		const nextAction = stepResult.next_action;
		if (DIRECT_COMMAND_ACTIONS.has(nextAction)) {
			nextCommand = { type: nextAction };
			continue;
		}

		if (nextAction === "complete_provider_response") {
			if (!stepResult.prepared_provider_request) {
				throw new Error("PI loop requested a provider response with no prepared request.");
			}
			const result = await providerActivities.run_provider_call(
				input.prepared.session_id,
				input.prepared.message_id,
				buildProviderCallRequest("provider", stepResult.prepared_provider_request),
			);
			if (result.kind !== "assistant_message") {
				throw new Error(`Provider response returned unsupported result kind ${result.kind}.`);
			}
			if (!result.message_json) {
				throw new Error("Provider response returned no assistant message.");
			}
			await recordProviderCostIfPresent(costActivities, input.prepared, result);
			nextCommand = {
				type: "complete_provider_response",
				message: result.message_json,
			};
			continue;
		}

		if (nextAction === "complete_tool_call") {
			if (pendingToolRequests.length === 0) {
				throw new Error("PI loop is awaiting a tool result with no prepared request.");
			}
			const [request, ...remaining] = pendingToolRequests;
			const completed = await hostActivities.run_tool_call(
				input.prepared.session_id,
				input.prepared.message_id,
				request,
			);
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
			const result = await providerActivities.run_provider_call(
				input.prepared.session_id,
				input.prepared.message_id,
				buildProviderCallRequest("compaction", stepResult.prepared_compaction_request),
			);
			if (result.kind !== "raw_result") {
				throw new Error(`Compaction returned unsupported result kind ${result.kind}.`);
			}
			await recordProviderCostIfPresent(costActivities, input.prepared, result);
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

async function recordProviderCostIfPresent(
	costActivities: {
		record_provider_cost(sessionId: string, messageId: string, cost: PiProviderCost): Promise<void>;
	},
	prepared: PiLoopPreparedTurn,
	result: PiProviderCallResult,
): Promise<void> {
	if (!result.cost_json) return;
	await costActivities.record_provider_cost(
		prepared.session_id,
		prepared.message_id,
		result.cost_json,
	);
}

function buildInitializeRequest(prepared: PiLoopPreparedTurn) {
	return {
		session_id: prepared.session_id,
		message_id: prepared.message_id,
		attempt: prepared.attempt,
		message_parts: prepared.message_parts,
		version_runtime_metadata_json: prepared.version_runtime_metadata_json ?? null,
		snapshot_ref: prepared.snapshot_ref ?? null,
		llm_config_json: prepared.llm_config_json ?? null,
		managed_skills: prepared.managed_skills ?? [],
		managed_custom_tools: prepared.managed_custom_tools ?? [],
	};
}

function buildProviderCallRequest(
	kind: PiProviderCallKind,
	request: PiPreparedProviderRequest,
): PiProviderCallRequest {
	return {
		kind,
		model_json: request.model_json,
		context_json: request.context_json,
		options_json: request.options_json,
	};
}

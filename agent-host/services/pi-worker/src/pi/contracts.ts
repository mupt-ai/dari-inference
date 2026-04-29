import type { PiWorkflowSnapshotRef } from "../snapshot_store.ts";
export type { PiWorkflowSnapshotRef } from "../snapshot_store.ts";

export type JsonValue =
	| null
	| boolean
	| number
	| string
	| JsonValue[]
	| { [key: string]: JsonValue };

export type PiLoopPreparedTurn = {
	session_id: string;
	message_id: string;
	attempt: number;
	message_parts: unknown[];
	version_runtime_metadata_json?: Record<string, unknown> | null;
	snapshot_ref?: PiWorkflowSnapshotRef | null;
	llm_config_json?: Record<string, unknown> | null;
	managed_skills?: unknown[];
	managed_custom_tools?: unknown[];
};

export type PiLoopWorkflowInput = {
	prepared: PiLoopPreparedTurn;
	activity_task_queue: string;
};

export type PiWorkflowKernelState = {
	session_id: string;
	message_id: string;
	attempt: number;
	snapshot_ref: PiWorkflowSnapshotRef;
};

export type PiLoopInitializeResult = {
	state: PiWorkflowKernelState;
	next_command_json: Record<string, unknown>;
};

export type PiToolExecutionRequest = {
	tool_call_id: string;
	tool_name: string;
	raw_arguments: unknown;
	args: unknown;
};

export type PiPreparedProviderRequest = {
	model_json: Record<string, unknown>;
	context_json: Record<string, unknown>;
	options_json: Record<string, unknown>;
};

export type SessionTurnEvent = {
	event_type: string;
	data: Record<string, unknown>;
};

export type SessionTurnResult = {
	status: string;
	output?: Record<string, unknown> | null;
	events?: SessionTurnEvent[];
};

export type PiLoopStepResult = {
	state: PiWorkflowKernelState;
	next_action: string;
	events?: SessionTurnEvent[];
	tool_execution_requests?: PiToolExecutionRequest[];
	prepared_provider_request?: PiPreparedProviderRequest | null;
	prepared_compaction_request?: PiPreparedProviderRequest | null;
	terminal_turn_result?: SessionTurnResult | null;
};

export type PiCompletedToolCall = {
	tool_call_id: string;
	result: JsonValue;
	is_error: boolean;
};

export type PiProviderCallKind = "provider" | "compaction";

export type PiProviderCallRequest = {
	kind: PiProviderCallKind;
	model_json: Record<string, unknown>;
	context_json: Record<string, unknown>;
	options_json: Record<string, unknown>;
};

export type PiProviderCost = {
	provider: "openrouter";
	provider_request_id?: string | null;
	model?: string | null;
	input_tokens?: number | null;
	cached_input_tokens?: number | null;
	reasoning_tokens?: number | null;
	output_tokens?: number | null;
	input_cost_usd?: string | null;
	cached_input_cost_usd?: string | null;
	reasoning_cost_usd?: string | null;
	output_cost_usd?: string | null;
	total_cost_usd: string;
	started_at?: string | null;
	ended_at?: string | null;
	metadata_json?: Record<string, unknown> | null;
};

export type PiProviderCallResult =
	| {
			kind: "assistant_message";
			message_json?: Record<string, unknown>;
			result_json?: never;
			cost_json?: PiProviderCost | null;
	  }
	| {
			kind: "raw_result";
			result_json?: JsonValue;
			message_json?: never;
			cost_json?: PiProviderCost | null;
	  };

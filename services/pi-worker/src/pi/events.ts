import { requireArray } from "./internal.ts";

export function buildBoundaryEvents(
	result: Record<string, unknown>,
	toolRequests: Array<{
		tool_call_id: string;
		tool_name: string;
		raw_arguments: unknown;
		args: unknown;
	}>,
) {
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

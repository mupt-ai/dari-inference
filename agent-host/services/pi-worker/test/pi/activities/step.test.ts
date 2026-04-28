import assert from "node:assert/strict";
import test from "node:test";

import { stepWorkflowState } from "../../../src/pi/activities/step.ts";
import type { Settings } from "../../../src/settings.ts";
import {
	buildSnapshotStore,
	type PiWorkflowSnapshotRef,
	type SnapshotStore,
} from "../../../src/snapshot_store.ts";

function buildSettings(): Settings {
	return {
		healthPort: 8080,
		temporalAddress: "temporal.example:7233",
		temporalNamespace: "default",
		piKernelTemporalTaskQueue: "dari-pi-kernel",
		piWorkflowSnapshotStoreBackend: "memory",
	};
}

async function seedSnapshot(store: SnapshotStore, sessionId: string) {
	return store.writeSnapshot(sessionId, {
		environment: { model: { id: "gpt-5.4" } },
		sessionLog: { entries: [] },
		workflowState: { status: "ready" },
		schemaVersion: 1,
	});
}

function makePiStub(result: unknown) {
	return { stepSessionWorkflowState: async () => result };
}

function makeRequest(sessionId: string, ref: PiWorkflowSnapshotRef) {
	return {
		state: {
			session_id: sessionId,
			message_id: `msg_${sessionId}`,
			attempt: 1,
			snapshot_ref: ref,
		},
		command_json: { type: "step" },
	};
}

test("stepWorkflowState normalizes tool execution requests", async () => {
	const store = buildSnapshotStore(buildSettings());
	const ref = await seedSnapshot(store, "sess_tools");
	const pi = makePiStub({
		state: { terminalStatus: "running" },
		nextAction: "call_tools",
		toolExecutionRequests: [
			{
				toolCallId: "call_1",
				toolName: "read",
				rawArguments: '{"path":"x.ts"}',
				args: { path: "x.ts" },
			},
		],
	});

	const result = await stepWorkflowState(makeRequest("sess_tools", ref), store, pi);

	assert.equal(result.tool_execution_requests.length, 1);
	assert.deepEqual(result.tool_execution_requests[0], {
		tool_call_id: "call_1",
		tool_name: "read",
		raw_arguments: '{"path":"x.ts"}',
		args: { path: "x.ts" },
	});
});

test("stepWorkflowState defaults missing rawArguments and args to null", async () => {
	const store = buildSnapshotStore(buildSettings());
	const ref = await seedSnapshot(store, "sess_defaults");
	const pi = makePiStub({
		state: {},
		nextAction: "call_tools",
		toolExecutionRequests: [{ toolCallId: "c", toolName: "bash" }],
	});

	const result = await stepWorkflowState(makeRequest("sess_defaults", ref), store, pi);

	assert.equal(result.tool_execution_requests[0]?.raw_arguments, null);
	assert.equal(result.tool_execution_requests[0]?.args, null);
});

test("stepWorkflowState builds terminal_turn_result for completed status", async () => {
	const store = buildSnapshotStore(buildSettings());
	const ref = await seedSnapshot(store, "sess_completed");
	const pi = makePiStub({
		state: { terminalStatus: "completed" },
		nextAction: "finish",
		terminalMessages: [
			{
				role: "assistant",
				content: [
					{ type: "text", text: "hello" },
					{ type: "text", text: "world" },
				],
			},
		],
	});

	const result = await stepWorkflowState(makeRequest("sess_completed", ref), store, pi);

	assert.equal(result.terminal_turn_result?.status, "completed");
	assert.deepEqual(result.terminal_turn_result?.output, {
		parts: [
			{ type: "text", text: "hello" },
			{ type: "text", text: "world" },
		],
	});
	assert.equal(result.terminal_turn_result?.events.length, 2);
});

test("stepWorkflowState builds terminal_turn_result for failed status with errorMessage", async () => {
	const store = buildSnapshotStore(buildSettings());
	const ref = await seedSnapshot(store, "sess_failed");
	const pi = makePiStub({
		state: { terminalStatus: "failed" },
		nextAction: "finish",
		terminalMessages: [
			{ role: "assistant", errorMessage: "provider unreachable" },
		],
	});

	const result = await stepWorkflowState(makeRequest("sess_failed", ref), store, pi);

	assert.equal(result.terminal_turn_result?.status, "failed");
	assert.deepEqual(result.terminal_turn_result?.output, {
		error: { message: "provider unreachable" },
	});
});

test("stepWorkflowState surfaces provider metadata on failed terminal result", async () => {
	const store = buildSnapshotStore(buildSettings());
	const ref = await seedSnapshot(store, "sess_failed_rich");
	const pi = makePiStub({
		state: { terminalStatus: "failed" },
		nextAction: "finish",
		terminalMessages: [
			{
				role: "assistant",
				api: "openai-responses",
				provider: "openai",
				model: "gpt-5.4",
				stopReason: "error",
				errorMessage:
					"OpenAI Responses request failed with 402: This request requires more credits.",
			},
		],
	});

	const result = await stepWorkflowState(makeRequest("sess_failed_rich", ref), store, pi);

	assert.equal(result.terminal_turn_result?.status, "failed");
	assert.deepEqual(result.terminal_turn_result?.output, {
		error: {
			message:
				"OpenAI Responses request failed with 402: This request requires more credits.",
			provider: "openai",
			api: "openai-responses",
			model: "gpt-5.4",
			stop_reason: "error",
			status_code: 402,
		},
	});
});

test("stepWorkflowState prefers the last error-bearing assistant message", async () => {
	const store = buildSnapshotStore(buildSettings());
	const ref = await seedSnapshot(store, "sess_failed_retry");
	const pi = makePiStub({
		state: { terminalStatus: "failed" },
		nextAction: "finish",
		terminalMessages: [
			{
				role: "assistant",
				provider: "openai",
				stopReason: "error",
				errorMessage: "real upstream failure",
			},
			{ role: "assistant", content: [{ type: "text", text: "retry attempted" }] },
		],
	});

	const result = await stepWorkflowState(makeRequest("sess_failed_retry", ref), store, pi);

	assert.equal(
		(result.terminal_turn_result?.output as any)?.error?.message,
		"real upstream failure",
	);
	assert.equal(
		(result.terminal_turn_result?.output as any)?.error?.provider,
		"openai",
	);
});

test("stepWorkflowState interleaves tool_call and tool_result parts in completed output", async () => {
	const store = buildSnapshotStore(buildSettings());
	const ref = await seedSnapshot(store, "sess_tool_parts");
	const pi = makePiStub({
		state: { terminalStatus: "completed" },
		nextAction: "finish",
		terminalMessages: [
			{
				role: "assistant",
				content: [
					{ type: "text", text: "running bash" },
					{
						type: "toolCall",
						id: "call_1",
						name: "bash",
						arguments: { command: "ls" },
					},
				],
			},
			{
				role: "toolResult",
				toolCallId: "call_1",
				toolName: "bash",
				content: [{ type: "text", text: "file1\nfile2" }],
				isError: false,
			},
			{
				role: "assistant",
				content: [{ type: "text", text: "done" }],
			},
		],
	});

	const result = await stepWorkflowState(makeRequest("sess_tool_parts", ref), store, pi);

	assert.equal(result.terminal_turn_result?.status, "completed");
	assert.deepEqual(result.terminal_turn_result?.output, {
		parts: [
			{ type: "text", text: "running bash" },
			{
				type: "tool_call",
				id: "call_1",
				name: "bash",
				arguments: { command: "ls" },
			},
			{
				type: "tool_result",
				tool_call_id: "call_1",
				tool_name: "bash",
				content: [{ type: "text", text: "file1\nfile2" }],
				is_error: false,
			},
			{ type: "text", text: "done" },
		],
	});
	assert.equal(result.terminal_turn_result?.events.length, 2);
});

test("stepWorkflowState returns null terminal_turn_result when status is non-terminal", async () => {
	const store = buildSnapshotStore(buildSettings());
	const ref = await seedSnapshot(store, "sess_running");
	const pi = makePiStub({
		state: { terminalStatus: "running" },
		nextAction: "call_provider",
	});

	const result = await stepWorkflowState(makeRequest("sess_running", ref), store, pi);

	assert.equal(result.terminal_turn_result, null);
});

test("stepWorkflowState maps native provider and prepared compaction requests", async () => {
	const store = buildSnapshotStore(buildSettings());
	const ref = await seedSnapshot(store, "sess_provider");
	const pi = makePiStub({
		state: {},
		nextAction: "call_provider",
		providerRequest: {
			model: {
				id: "gpt-5.4",
				api: "openai-responses",
				baseUrl: "https://openrouter.ai/api/v1",
				reasoning: true,
				name: "GPT-5.4",
				provider: "openai",
				cost: { input: 1, output: 2 },
			},
			context: { messages: ["hello"] },
			options: { temperature: 0.5 },
		},
		preparedCompactionRequest: {
			model: { id: "gpt-5.4", name: "GPT-5.4" },
			context: { messages: [] },
			options: { max_tokens: 1024 },
		},
	});

	const result = await stepWorkflowState(makeRequest("sess_provider", ref), store, pi);

	assert.deepEqual(result.prepared_provider_request, {
		model_json: {
			id: "gpt-5.4",
			api: "openai-responses",
			baseUrl: "https://openrouter.ai/api/v1",
			reasoning: true,
		},
		context_json: { messages: ["hello"] },
		options_json: { temperature: 0.5 },
	});
	assert.deepEqual(result.prepared_compaction_request, {
		model_json: { id: "gpt-5.4" },
		context_json: { messages: [] },
		options_json: { max_tokens: 1024 },
	});
});

test("stepWorkflowState writes a new snapshot and preserves environment", async () => {
	const store = buildSnapshotStore(buildSettings());
	const ref = await seedSnapshot(store, "sess_snapshot");
	const pi = makePiStub({
		state: { status: "awaiting_tool" },
		sessionLog: { entries: ["stepped"] },
		nextAction: "call_tools",
	});

	const result = await stepWorkflowState(makeRequest("sess_snapshot", ref), store, pi);

	assert.notEqual(result.state.snapshot_ref.object_key, ref.object_key);
	const written = await store.readSnapshot(result.state.snapshot_ref);
	assert.deepEqual(written.environment, { model: { id: "gpt-5.4" } });
	assert.deepEqual(written.workflowState, { status: "awaiting_tool" });
	assert.deepEqual(written.sessionLog, { entries: ["stepped"] });
});

test("stepWorkflowState emits tool.call.prepared events before SDK events", async () => {
	const store = buildSnapshotStore(buildSettings());
	const ref = await seedSnapshot(store, "sess_events");
	const pi = makePiStub({
		state: {},
		nextAction: "call_tools",
		toolExecutionRequests: [{ toolCallId: "c1", toolName: "read" }],
		coreEvents: [{ type: "turn_start" }],
	});

	const result = await stepWorkflowState(makeRequest("sess_events", ref), store, pi);

	assert.equal(result.events[0]?.event_type, "tool.call.prepared");
	assert.equal(result.events[0]?.data.tool_call_id, "c1");
	assert.equal(result.events[1]?.event_type, "assistant.turn.start");
});

test("stepWorkflowState normalizes session events and session ops", async () => {
	const store = buildSnapshotStore(buildSettings());
	const ref = await seedSnapshot(store, "sess_normalize");
	const pi = makePiStub({
		state: {},
		nextAction: "continue",
		sessionEvents: [{ type: "queue_update", queueLength: 3 }],
		sessionOps: [
			{ type: "append_message", message: { role: "assistant", content: "hi" } },
		],
	});

	const result = await stepWorkflowState(makeRequest("sess_normalize", ref), store, pi);

	const queueEvent = result.events.find((e) => e.event_type === "session.queue.updated");
	assert.ok(queueEvent, "expected queue event");
	assert.equal(queueEvent?.data.queueLength, 3);
	const persistedEvent = result.events.find((e) => e.event_type === "session.message.persisted");
	assert.ok(persistedEvent, "expected session message persisted event");
});

test("stepWorkflowState returns the passed-through state identifiers", async () => {
	const store = buildSnapshotStore(buildSettings());
	const ref = await seedSnapshot(store, "sess_identity");
	const pi = makePiStub({ state: {}, nextAction: "continue" });

	const result = await stepWorkflowState(
		{
			state: {
				session_id: "sess_identity",
				message_id: "msg_abc",
				attempt: 7,
				snapshot_ref: ref,
			},
			command_json: null,
		},
		store,
		pi,
	);

	assert.equal(result.state.session_id, "sess_identity");
	assert.equal(result.state.message_id, "msg_abc");
	assert.equal(result.state.attempt, 7);
});

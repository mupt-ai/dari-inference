import assert from "node:assert/strict";
import test from "node:test";

import { buildSessionLoopAdapter } from "../../src/pi/session_loop_adapter.ts";

class FakeSessionManager {
	messages: unknown[];

	constructor(messages: unknown[] = []) {
		this.messages = [...messages];
	}

	static inMemory() {
		return new FakeSessionManager();
	}

	static fromSnapshot(snapshot: Record<string, unknown>) {
		return new FakeSessionManager(Array.isArray(snapshot.messages) ? snapshot.messages : []);
	}

	newSession() {}

	appendMessage(message: unknown) {
		this.messages.push(message);
	}

	appendCustomMessageEntry() {}

	appendCompaction() {}

	toSnapshot() {
		return { messages: [...this.messages] };
	}
}

class FakeInMemoryStore {
	static inMemory() {
		return new FakeInMemoryStore();
	}
}

test("stepSessionWorkflowState snapshots the runtime session log without reapplying returned ops", async () => {
	const adapter = buildSessionLoopAdapter({
		SessionManager: FakeSessionManager,
		AuthStorage: FakeInMemoryStore,
		SettingsManager: FakeInMemoryStore,
		ModelRegistry: FakeInMemoryStore,
		createExtensionRuntime() {
			return {};
		},
		async createAgentSession(options: { sessionManager: FakeSessionManager }) {
			return {
				session: {
					sessionManager: options.sessionManager,
					agent: {
						state: {},
					},
				},
			};
		},
		async stepSessionLoop(_workflowState: unknown, _command: unknown, runtime: any) {
			const message = { role: "user", content: "hello" };
			runtime.session.sessionManager.appendMessage(message);
			return {
				state: { terminalStatus: "completed" },
				nextAction: "finish",
			};
		},
	});

	const result = await adapter.stepSessionWorkflowState(
		{},
		{ cwd: "/workspace" },
		{ messages: [] },
		{ type: "step" },
	);

	assert.deepEqual(result.sessionLog, {
		messages: [{ role: "user", content: "hello" }],
	});
});

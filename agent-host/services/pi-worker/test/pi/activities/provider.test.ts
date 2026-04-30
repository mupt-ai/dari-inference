import assert from "node:assert/strict";
import test from "node:test";

import {
	fauxAssistantMessage,
	fauxText,
	fauxToolCall,
	registerFauxProvider,
} from "@mariozechner/pi-ai";

import { runProviderCall } from "../../../src/pi/activities/provider.ts";

const settings = {
	dariManagedOpenrouterApiKey: "test-key-not-logged",
	piRunnerTimeoutSeconds: 30,
	piProviderObjectStoreBackend: undefined,
	piProviderObjectStoreBucket: undefined,
	piProviderObjectStoreFilesystemRoot: "/tmp/agent-host-object-store",
};

test("runProviderCall returns pi-ai assistant messages for provider requests", async () => {
	const registration = registerFauxProvider();
	try {
		const model = registration.getModel();
		registration.setResponses([
			fauxAssistantMessage([
				fauxText("hello"),
				fauxToolCall("read", { path: "AGENTS.md" }),
			], { stopReason: "toolUse" }),
		]);

		const result = await runProviderCall(
			"sess_1",
			"msg_1",
			{
				kind: "provider",
				model_json: model as any,
				context_json: {
					messages: [{ role: "user", content: "hi", timestamp: 1 }],
					tools: [{ name: "read", description: "Read", parameters: { type: "object" } }],
				},
				options_json: { sessionId: "sess_1" },
			},
			settings,
		);

		assert.equal(result.kind, "assistant_message");
		assert.equal(result.message_json?.role, "assistant");
		assert.equal(result.message_json?.stopReason, "toolUse");
		assert.deepEqual(result.message_json?.content, [
			{ type: "text", text: "hello" },
			{
				type: "toolCall",
				id: (result.message_json?.content as any[])[1].id,
				name: "read",
				arguments: { path: "AGENTS.md" },
			},
		]);
	} finally {
		registration.unregister();
	}
});

test("runProviderCall returns raw pi-ai messages for compaction requests", async () => {
	const registration = registerFauxProvider();
	try {
		const model = registration.getModel();
		registration.setResponses([fauxAssistantMessage([fauxText("summary")])]);

		const result = await runProviderCall(
			"sess_1",
			"msg_1",
			{
				kind: "compaction",
				model_json: model as any,
				context_json: { messages: [{ role: "user", content: "compact", timestamp: 1 }] },
				options_json: {},
			},
			settings,
		);

		assert.equal(result.kind, "raw_result");
		assert.equal((result.result_json as any).role, "assistant");
		assert.deepEqual((result.result_json as any).content, [{ type: "text", text: "summary" }]);
	} finally {
		registration.unregister();
	}
});

test("runProviderCall requires the managed OpenRouter key", async () => {
	await assert.rejects(
		() =>
			runProviderCall(
				"sess_1",
				"msg_1",
				{
					kind: "provider",
					model_json: { id: "openai/gpt-5.1" },
					context_json: { messages: [] },
					options_json: {},
				},
				{
					dariManagedOpenrouterApiKey: undefined,
					piRunnerTimeoutSeconds: 30,
					piProviderObjectStoreBackend: undefined,
					piProviderObjectStoreBucket: undefined,
					piProviderObjectStoreFilesystemRoot: "/tmp/agent-host-object-store",
				},
			),
		/DARI_MANAGED_OPENROUTER_API_KEY/,
	);
});

test("runProviderCall rejects malformed provider contexts", async () => {
	await assert.rejects(
		() =>
			runProviderCall(
				"sess_1",
				"msg_1",
				{
					kind: "provider",
					model_json: { id: "openai/gpt-5.1" },
					context_json: {},
					options_json: {},
				},
				settings,
			),
		/context_json\.messages/,
	);
});

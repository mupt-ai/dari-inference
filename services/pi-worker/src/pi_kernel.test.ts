import assert from "node:assert/strict";
import test from "node:test";

import { createPiKernelActivities } from "./pi_kernel.ts";
import { buildSnapshotStore } from "./snapshot_store.ts";
import type { Settings } from "./settings.ts";

function buildSettings(): Settings {
	return {
		healthPort: 8080,
		temporalAddress: "temporal.example:7233",
		temporalNamespace: "default",
		piKernelTemporalTaskQueue: "dari-pi-kernel",
		piWorkflowSnapshotStoreBackend: "memory",
	};
}

test("pi_initialize_workflow_state applies llm manifest config to the captured model", async () => {
	const snapshotStore = buildSnapshotStore(buildSettings());
	const activities = createPiKernelActivities(snapshotStore);

	const initialized = await activities.pi_initialize_workflow_state({
		session_id: "sess_123",
		message_id: "msg_123",
		attempt: 1,
		llm_config_json: {
			model: "gpt-4.1-mini",
			base_url: "https://openai-compatible.example/v1",
			api_key_secret: "COMPAT_API_KEY",
		},
		message_parts: [{ type: "text", text: "hello" }],
		version_runtime_metadata_json: null,
	});
	const snapshot = await snapshotStore.readSnapshot(initialized.state.snapshot_ref);
	const model = snapshot.environment.model as Record<string, unknown>;

	assert.equal(model.provider, "openai");
	assert.equal(model.id, "gpt-4.1-mini");
	assert.equal(model.api, "openai-responses");
	assert.equal(model.baseUrl, "https://openai-compatible.example/v1");
});

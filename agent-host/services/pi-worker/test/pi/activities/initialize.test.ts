import assert from "node:assert/strict";
import test from "node:test";

import type { Settings } from "../../../src/settings.ts";
import { buildSnapshotStore } from "../../../src/snapshot_store.ts";

import { initializeWorkflowStateWithPi } from "../../../src/pi/activities/initialize.ts";

function buildSettings(): Settings {
	return {
		healthPort: 8080,
		temporalAddress: "temporal.example:7233",
		temporalNamespace: "default",
		piKernelTemporalTaskQueue: "dari-pi-kernel",
		piWorkflowSnapshotStoreBackend: "memory",
	};
}

const piStub = {
	buildWorkflowEnvironmentSnapshot: (input: unknown) => structuredClone(input),
	emptySessionLogSnapshot: ({ cwd, sessionId }: { cwd: string; sessionId: string }) => ({
		header: { cwd, sessionId },
		entries: [],
	}),
	initializeWorkflowState: async () => ({ phase: "initialized" }),
};

function initializeForTest(rawRequest: unknown, snapshotStore: ReturnType<typeof buildSnapshotStore>) {
	return initializeWorkflowStateWithPi(rawRequest, snapshotStore, piStub);
}

test("pi_initialize_workflow_state applies llm manifest config to the captured model", async () => {
	const snapshotStore = buildSnapshotStore(buildSettings());

	const initialized = await initializeForTest(
		{
			session_id: "sess_123",
			message_id: "msg_123",
			attempt: 1,
			llm_config_json: {
				model: "o3-mini",
				base_url: "https://openai-compatible.example/v1",
				api_key_secret: "COMPAT_API_KEY",
			},
			message_parts: [{ type: "text", text: "hello" }],
			version_runtime_metadata_json: null,
		},
		snapshotStore,
	);
	const snapshot = await snapshotStore.readSnapshot(initialized.state.snapshot_ref);
	const model = snapshot.environment.model as Record<string, unknown>;

	assert.equal(model.provider, "openai");
	assert.equal(model.id, "o3-mini");
	assert.equal(model.api, "openai-responses");
	assert.equal(model.baseUrl, "https://openai-compatible.example/v1");
	assert.deepEqual(model.input, ["text"]);
});

test("pi_initialize_workflow_state defaults unknown OpenAI-compatible model ids to text-only input", async () => {
	const snapshotStore = buildSnapshotStore(buildSettings());

	const initialized = await initializeForTest(
		{
			session_id: "sess_vision",
			message_id: "msg_vision",
			attempt: 1,
			llm_config_json: {
				model: "custom-vision-deployment",
				base_url: "https://openai-compatible.example/v1",
				api_key_secret: "COMPAT_API_KEY",
			},
			message_parts: [{ type: "text", text: "hello" }],
			version_runtime_metadata_json: null,
		},
		snapshotStore,
	);
	const snapshot = await snapshotStore.readSnapshot(initialized.state.snapshot_ref);
	const model = snapshot.environment.model as Record<string, unknown>;

	assert.equal(model.id, "custom-vision-deployment");
	assert.deepEqual(model.input, ["text"]);
});

test("pi_initialize_workflow_state injects managed skills into the captured environment", async () => {
	const snapshotStore = buildSnapshotStore(buildSettings());
	const initialized = await initializeForTest(
		{
			session_id: "sess_skill_test",
			message_id: "msg_skill_test",
			attempt: 1,
			message_parts: [{ type: "text", text: "hello" }],
			version_runtime_metadata_json: null,
			managed_skills: [
				{
					name: "review",
					description: "Review code changes.",
					location: ".dari/agent-resources/source-bundle/skills/review/SKILL.md",
					base_dir: ".dari/agent-resources/source-bundle/skills/review",
					content: "Use checklist.md before you summarize.",
				},
			],
		},
		snapshotStore,
	);
	const snapshot = await snapshotStore.readSnapshot(
		initialized.state.snapshot_ref,
	);
	const skills = snapshot.environment.skills as Array<Record<string, unknown>>;

	assert.equal(skills.length, 1);
	assert.deepEqual(skills[0], {
		name: "review",
		description: "Review code changes.",
		location: ".dari/agent-resources/source-bundle/skills/review/SKILL.md",
		baseDir: ".dari/agent-resources/source-bundle/skills/review",
		content: "Use checklist.md before you summarize.",
		disableModelInvocation: false,
	});
});

test("pi_initialize_workflow_state preserves disable-model-invocation on managed skills", async () => {
	const snapshotStore = buildSnapshotStore(buildSettings());
	const initialized = await initializeForTest(
		{
			session_id: "sess_skill_disable_model_test",
			message_id: "msg_skill_disable_model_test",
			attempt: 1,
			message_parts: [{ type: "text", text: "hello" }],
			version_runtime_metadata_json: null,
			managed_skills: [
				{
					name: "review",
					description: "Review code changes.",
					location: ".dari/agent-resources/source-bundle/skills/review/SKILL.md",
					base_dir: ".dari/agent-resources/source-bundle/skills/review",
					content: "Use checklist.md before you summarize.",
					disable_model_invocation: true,
				},
			],
		},
		snapshotStore,
	);
	const snapshot = await snapshotStore.readSnapshot(
		initialized.state.snapshot_ref,
	);
	const skills = snapshot.environment.skills as Array<Record<string, unknown>>;

	assert.equal(skills.length, 1);
	assert.equal(skills[0]?.disableModelInvocation, true);
});

test("pi_initialize_workflow_state tolerates null disable-model-invocation on managed skills", async () => {
	const snapshotStore = buildSnapshotStore(buildSettings());
	const initialized = await initializeForTest(
		{
			session_id: "sess_skill_null_disable_model_test",
			message_id: "msg_skill_null_disable_model_test",
			attempt: 1,
			message_parts: [{ type: "text", text: "hello" }],
			version_runtime_metadata_json: null,
			managed_skills: [
				{
					name: "review",
					description: "Review code changes.",
					location: ".dari/agent-resources/source-bundle/skills/review/SKILL.md",
					base_dir: ".dari/agent-resources/source-bundle/skills/review",
					content: "Use checklist.md before you summarize.",
					disable_model_invocation: null,
				},
			],
		},
		snapshotStore,
	);
	const snapshot = await snapshotStore.readSnapshot(
		initialized.state.snapshot_ref,
	);
	const skills = snapshot.environment.skills as Array<Record<string, unknown>>;

	assert.equal(skills.length, 1);
	assert.equal(skills[0]?.disableModelInvocation, false);
});

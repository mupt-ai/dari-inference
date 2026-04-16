import assert from "node:assert/strict";
import test from "node:test";

import {
	buildInitialWorkflowInput,
	createPiKernelActivities,
} from "./pi_kernel.ts";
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

test("buildInitialWorkflowInput renders file parts as workspace references", () => {
	const input = buildInitialWorkflowInput(
		[
			{ type: "text", text: "read the upload" },
			{
				type: "file",
				file_id: "file_123",
				filename: "hello.py",
				content_type: "text/x-python",
				size_bytes: 18,
				workspace_path: ".dari/uploads/file_123/hello.py",
			},
		],
		{ model: { id: "gpt-5.4", input: ["text", "image"] } },
	);

	assert.deepEqual(input, [
		{
			role: "user",
			content: [
				{ type: "text", text: "read the upload" },
				{
					type: "text",
					text:
						"Attached file available in the workspace.\n"
						+ "file_id: file_123\n"
						+ "filename: hello.py\n"
						+ "workspace_path: .dari/uploads/file_123/hello.py\n"
						+ "content_type: text/x-python\n"
						+ "size_bytes: 18",
				},
			],
		},
	]);
});

test("buildInitialWorkflowInput includes native image content for image parts", () => {
	const input = buildInitialWorkflowInput(
		[
			{
				type: "image",
				file_id: "file_img",
				filename: "diagram.png",
				content_type: "image/png",
				size_bytes: 12,
				bucket: "files-bucket",
				storage_key: "files/file_img",
				workspace_path: ".dari/uploads/file_img/diagram.png",
				mimeType: "image/png",
			},
		],
		{ model: { id: "gpt-5.4", input: ["text", "image"] } },
	);

	assert.deepEqual(input, [
		{
			role: "user",
			content: [
				{
					type: "text",
					text:
						"Attached image available in the workspace.\n"
						+ "file_id: file_img\n"
						+ "filename: diagram.png\n"
						+ "workspace_path: .dari/uploads/file_img/diagram.png\n"
						+ "content_type: image/png\n"
						+ "size_bytes: 12\n"
						+ "This image is also included as native image input.",
				},
				{
					type: "image",
					mimeType: "image/png",
					bucket: "files-bucket",
					storageKey: "files/file_img",
					fileId: "file_img",
				},
			],
		},
	]);
});

test("buildInitialWorkflowInput rejects image parts for text-only models", () => {
	assert.throws(
		() =>
			buildInitialWorkflowInput(
				[
					{
						type: "image",
						file_id: "file_img",
						filename: "diagram.png",
						bucket: "files-bucket",
						storage_key: "files/file_img",
						workspace_path: ".dari/uploads/file_img/diagram.png",
						mimeType: "image/png",
					},
				],
				{ model: { id: "o3-mini", input: ["text"] } },
			),
		/do(es)? not support image input/,
	);
});

test("pi_initialize_workflow_state applies llm manifest config to the captured model", async () => {
	const snapshotStore = buildSnapshotStore(buildSettings());
	const activities = createPiKernelActivities(snapshotStore);

	const initialized = await activities.pi_initialize_workflow_state({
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
	});
	const snapshot = await snapshotStore.readSnapshot(initialized.state.snapshot_ref);
	const model = snapshot.environment.model as Record<string, unknown>;

	assert.equal(model.provider, "openai");
	assert.equal(model.id, "o3-mini");
	assert.equal(model.api, "openai-responses");
	assert.equal(model.baseUrl, "https://openai-compatible.example/v1");
	assert.deepEqual(model.input, ["text"]);
});

test("pi_initialize_workflow_state keeps image input enabled for unknown OpenAI-compatible model ids", async () => {
	const snapshotStore = buildSnapshotStore(buildSettings());
	const activities = createPiKernelActivities(snapshotStore);

	const initialized = await activities.pi_initialize_workflow_state({
		session_id: "sess_vision",
		message_id: "msg_vision",
		attempt: 1,
		llm_config_json: {
			model: "custom-vision-deployment",
			base_url: "https://openai-compatible.example/v1",
			api_key_secret: "COMPAT_API_KEY",
		},
		message_parts: [
			{
				type: "image",
				file_id: "file_img",
				filename: "diagram.png",
				content_type: "image/png",
				size_bytes: 12,
				bucket: "files-bucket",
				storage_key: "files/file_img",
				workspace_path: ".dari/uploads/file_img/diagram.png",
				mimeType: "image/png",
			},
		],
		version_runtime_metadata_json: null,
	});
	const snapshot = await snapshotStore.readSnapshot(initialized.state.snapshot_ref);
	const model = snapshot.environment.model as Record<string, unknown>;

	assert.equal(model.id, "custom-vision-deployment");
	assert.deepEqual(model.input, ["text", "image"]);
});

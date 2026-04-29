import assert from "node:assert/strict";
import test from "node:test";

import { loadSettings } from "../src/settings.ts";

test("loadSettings requires an explicit local snapshot backend when no bucket is configured", () => {
	assert.throws(
		() =>
			loadSettings({
				TEMPORAL_ADDRESS: "temporal.example:7233",
				TEMPORAL_NAMESPACE: "default",
			}),
		/PI_WORKFLOW_SNAPSHOT_STORE_BACKEND is required unless PI_WORKFLOW_SNAPSHOT_BUCKET is set/,
	);
});

test("loadSettings uses generic queue defaults", () => {
	const settings = loadSettings({
		TEMPORAL_ADDRESS: "temporal.example:7233",
		TEMPORAL_NAMESPACE: "default",
		PI_WORKFLOW_SNAPSHOT_STORE_BACKEND: "filesystem",
	});

	assert.equal(settings.piKernelTemporalTaskQueue, "dari-pi-kernel");
	assert.equal(settings.piWorkflowSnapshotStoreBackend, "filesystem");
	assert.equal(settings.piWorkflowSnapshotBucket, undefined);
	assert.equal(
		settings.piWorkflowSnapshotFilesystemRoot,
		"/tmp/pi-workflow-snapshots",
	);
});

test("loadSettings infers gcs workflow snapshots when a bucket is configured", () => {
	const settings = loadSettings({
		TEMPORAL_ADDRESS: "temporal.example:7233",
		TEMPORAL_NAMESPACE: "default",
		PI_WORKFLOW_SNAPSHOT_BUCKET: "pi-workflow-snapshots",
	});

	assert.equal(settings.piWorkflowSnapshotStoreBackend, "gcs");
	assert.equal(settings.piWorkflowSnapshotBucket, "pi-workflow-snapshots");
	assert.equal(settings.piWorkflowSnapshotFilesystemRoot, undefined);
});

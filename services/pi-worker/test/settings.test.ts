import assert from "node:assert/strict";
import test from "node:test";

import { loadSettings } from "../src/settings.ts";

test("loadSettings uses generic queue defaults", () => {
	const settings = loadSettings({
		TEMPORAL_ADDRESS: "temporal.example:7233",
		TEMPORAL_NAMESPACE: "default",
	});

	assert.equal(settings.piKernelTemporalTaskQueue, "dari-pi-kernel");
	assert.equal(settings.piWorkflowSnapshotStoreBackend, "memory");
	assert.equal(settings.piWorkflowSnapshotBucket, undefined);
});

test("loadSettings infers gcs workflow snapshots when a bucket is configured", () => {
	const settings = loadSettings({
		TEMPORAL_ADDRESS: "temporal.example:7233",
		TEMPORAL_NAMESPACE: "default",
		PI_WORKFLOW_SNAPSHOT_BUCKET: "pi-workflow-snapshots",
	});

	assert.equal(settings.piWorkflowSnapshotStoreBackend, "gcs");
	assert.equal(settings.piWorkflowSnapshotBucket, "pi-workflow-snapshots");
});

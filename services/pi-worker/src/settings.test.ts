import assert from "node:assert/strict";
import test from "node:test";

import { loadSettings } from "./settings.ts";

test("loadSettings uses generic queue defaults", () => {
	const settings = loadSettings({
		TEMPORAL_ADDRESS: "temporal.example:7233",
		TEMPORAL_NAMESPACE: "default",
	});

	assert.equal(settings.piKernelTemporalTaskQueue, "dari-pi-kernel");
	assert.equal(settings.piWorkflowSnapshotStoreBackend, "memory");
	assert.equal(settings.piWorkflowSnapshotBucket, undefined);
});

test("loadSettings requires a bucket for gcs workflow snapshots", () => {
	assert.throws(
		() =>
			loadSettings({
				TEMPORAL_ADDRESS: "temporal.example:7233",
				TEMPORAL_NAMESPACE: "default",
				PI_WORKFLOW_SNAPSHOT_STORE_BACKEND: "gcs",
			}),
		/PI_WORKFLOW_SNAPSHOT_BUCKET is required/,
	);
});

import assert from "node:assert/strict";
import { mkdtemp, rm } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join } from "node:path";
import test from "node:test";

import {
	buildInMemorySnapshotStore,
	buildSnapshotObjectKey,
	buildSnapshotStore,
	type PiWorkflowSnapshotBundle,
} from "../src/snapshot_store.ts";
import type { Settings } from "../src/settings.ts";

function buildSettings(): Settings {
	return {
		healthPort: 8080,
		temporalAddress: "temporal.example:7233",
		temporalNamespace: "default",
		piKernelTemporalTaskQueue: "dari-pi-kernel",
		piWorkflowSnapshotStoreBackend: "filesystem",
		piWorkflowSnapshotFilesystemRoot: "/tmp/pi-workflow-snapshots-test",
	};
}

test("buildSnapshotObjectKey normalizes workflow snapshot paths", () => {
	assert.equal(
		buildSnapshotObjectKey("sess_123", "snap_123"),
		"session-runtimes/pi/sess_123/snapshots/snap_123.json",
	);
	assert.throws(() => buildSnapshotObjectKey("   "), /session_id must be non-empty/);
	assert.throws(
		() => buildSnapshotObjectKey("sess_123", "   "),
		/snapshot_id must be non-empty/,
	);
});

test("memory snapshot store round-trips workflow snapshots", async () => {
	const store = buildInMemorySnapshotStore();
	const bundle: PiWorkflowSnapshotBundle = {
		environment: { model: { id: "gpt-5.5" } },
		sessionLog: { entries: [] },
		workflowState: { status: "ready" },
		schemaVersion: 1,
	};

	const ref = await store.writeSnapshot("sess_123", bundle);
	const restored = await store.readSnapshot(ref);

	assert.equal(ref.bucket, null);
	assert.match(
		ref.object_key,
		/^session-runtimes\/pi\/sess_123\/snapshots\/[\w-]+\.json$/,
	);
	assert.equal(ref.schema_version, 1);
	assert.deepEqual(restored, bundle);
});

test("memory snapshot store keeps prior refs readable after later writes", async () => {
	const store = buildInMemorySnapshotStore();
	const firstBundle: PiWorkflowSnapshotBundle = {
		environment: { model: { id: "gpt-5.5" } },
		sessionLog: { entries: ["first"] },
		workflowState: { status: "ready" },
		schemaVersion: 1,
	};
	const secondBundle: PiWorkflowSnapshotBundle = {
		environment: { model: { id: "gpt-5.5" } },
		sessionLog: { entries: ["second"] },
		workflowState: { status: "awaiting_tool" },
		schemaVersion: 1,
	};

	const firstRef = await store.writeSnapshot("sess_123", firstBundle);
	const secondRef = await store.writeSnapshot("sess_123", secondBundle);

	assert.notEqual(firstRef.object_key, secondRef.object_key);
	assert.deepEqual(await store.readSnapshot(firstRef), firstBundle);
	assert.deepEqual(await store.readSnapshot(secondRef), secondBundle);
});

test("filesystem snapshot store round-trips workflow snapshots", async () => {
	const root = await mkdtemp(join(tmpdir(), "pi-workflow-snapshots-"));
	const store = buildSnapshotStore({
		...buildSettings(),
		piWorkflowSnapshotFilesystemRoot: root,
	});
	const bundle: PiWorkflowSnapshotBundle = {
		environment: { model: { id: "gpt-5.5" } },
		sessionLog: { entries: ["persisted"] },
		workflowState: { status: "ready" },
		schemaVersion: 1,
	};

	try {
		const ref = await store.writeSnapshot("sess_123", bundle);
		assert.equal(ref.bucket, null);
		assert.deepEqual(await store.readSnapshot(ref), bundle);
	} finally {
		await rm(root, { recursive: true, force: true });
	}
});

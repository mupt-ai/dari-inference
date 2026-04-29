import assert from "node:assert/strict";
import test from "node:test";

import type { Settings } from "../src/settings.ts";
import { runWorker } from "../src/worker.ts";

function buildSettings(): Settings {
	return {
		healthPort: 8080,
		temporalAddress: "temporal.example:7233",
		temporalNamespace: "dev-namespace",
		temporalApiKey: "temporal-api-key",
		piKernelTemporalTaskQueue: "dari-pi-kernel-dev",
		piWorkflowSnapshotStoreBackend: "filesystem",
		piWorkflowSnapshotFilesystemRoot: "/tmp/pi-workflow-snapshots-test",
	};
}

test("runWorker passes the configured namespace to Worker.create", async () => {
	const settings = buildSettings();
	const fakeConnection = { connection: true };
	const captured: {
		connect?: { address: string; tls?: Record<string, never>; apiKey?: string };
		createWorker?: {
			connection: unknown;
			namespace: string;
			taskQueue: string;
			activities: object;
			workflowsPath: string;
			identity: string;
		};
		healthPort?: number;
	} = {};

	await runWorker(settings, {
		startHealthServer: (port) => {
			captured.healthPort = port;
		},
		connect: async (options) => {
			captured.connect = options;
			return fakeConnection;
		},
		createWorker: async (options) => {
			captured.createWorker = options;
			return {
				run: async () => undefined,
			};
		},
	});

	assert.equal(captured.healthPort, 8080);
	assert.deepEqual(captured.connect, {
		address: "temporal.example:7233",
		tls: {},
		apiKey: "temporal-api-key",
	});
	assert.equal(captured.createWorker?.connection, fakeConnection);
	assert.equal(captured.createWorker?.namespace, "dev-namespace");
	assert.equal(captured.createWorker?.taskQueue, "dari-pi-kernel-dev");
	assert.match(captured.createWorker?.workflowsPath ?? "", /pi\/workflows\/index\.ts$/);
	assert.match(
		captured.createWorker?.identity ?? "",
		/^dari-pi-kernel-worker-\d+$/,
	);
});

import { createServer } from "node:http";
import { pathToFileURL } from "node:url";

import { NativeConnection, Worker } from "@temporalio/worker";

import { buildActivities } from "./activities.ts";
import { loadSettings, type Settings } from "./settings.ts";

interface WorkerRunnerDeps {
	connect(options: {
		address: string;
		tls?: Record<string, never>;
		apiKey?: string;
	}): Promise<unknown>;
	createWorker(options: {
		connection: unknown;
		namespace: string;
		taskQueue: string;
		activities: ReturnType<typeof buildActivities>;
		identity: string;
	}): Promise<{ run(): Promise<void> }>;
	startHealthServer(port: number): void;
}

const defaultDeps: WorkerRunnerDeps = {
	connect: (options) => NativeConnection.connect(options),
	createWorker: (options) => Worker.create(options),
	startHealthServer,
};

export async function runWorker(
	settings: Settings = loadSettings(),
	deps: WorkerRunnerDeps = defaultDeps,
) {
	deps.startHealthServer(settings.healthPort);

	const connection = await deps.connect({
		address: settings.temporalAddress,
		tls: settings.temporalApiKey ? {} : undefined,
		apiKey: settings.temporalApiKey,
	});

	const worker = await deps.createWorker({
		connection,
		namespace: settings.temporalNamespace,
		taskQueue: settings.piKernelTemporalTaskQueue,
		activities: buildActivities(settings),
		identity: `dari-pi-kernel-worker-${process.pid}`,
	});
	await worker.run();
}

function startHealthServer(port: number) {
	createServer((_request, response) => {
		response.writeHead(200, { "content-type": "application/json" });
		response.end(JSON.stringify({ ok: true }));
	}).listen(port, "0.0.0.0");
}

if (isEntrypoint(process.argv[1])) {
	runWorker().catch((error) => {
		console.error(error);
		process.exitCode = 1;
	});
}

function isEntrypoint(entryPath: string | undefined): boolean {
	if (!entryPath) {
		return false;
	}
	return import.meta.url === pathToFileURL(entryPath).href;
}

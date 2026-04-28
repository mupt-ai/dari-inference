import { createServer } from "node:http";
import { createRequire } from "node:module";
import { pathToFileURL } from "node:url";

import { NativeConnection, Worker } from "@temporalio/worker";

import { buildPiActivities } from "./pi/index.ts";
import { initSentry, Sentry } from "./sentry.ts";
import { loadSettings, type Settings } from "./settings.ts";

const require = createRequire(import.meta.url);
const WORKFLOWS_PATH = require.resolve("./pi/workflows/index.ts");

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
		activities: ReturnType<typeof buildPiActivities>;
		workflowsPath: string;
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
		activities: buildPiActivities(settings),
		workflowsPath: WORKFLOWS_PATH,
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

function startSentryHeartbeat(settings: Settings): void {
	const monitorSlug = `pi-worker-${settings.dariEnv}`;
	const monitorConfig = {
		schedule: { type: "interval" as const, value: 5, unit: "minute" as const },
		checkinMargin: 1,
		maxRuntime: 1,
		timezone: "UTC",
	};
	const checkIn = () => {
		Sentry.captureCheckIn({ monitorSlug, status: "ok" }, monitorConfig);
	};
	checkIn();
	setInterval(checkIn, 60_000).unref();
}

if (isEntrypoint(process.argv[1])) {
	const settings = loadSettings();
	const sentryActive = initSentry(settings);
	if (sentryActive) {
		process.on("unhandledRejection", (reason) => {
			Sentry.captureException(reason);
		});
		process.on("uncaughtException", (error) => {
			Sentry.captureException(error);
		});
		startSentryHeartbeat(settings);
	}
	runWorker(settings).catch((error) => {
		if (sentryActive) {
			Sentry.captureException(error);
		}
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

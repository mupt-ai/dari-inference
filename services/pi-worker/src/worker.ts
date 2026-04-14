import { createServer } from "node:http";

import { NativeConnection, Worker } from "@temporalio/worker";

import { buildActivities } from "./activities.ts";
import { loadSettings } from "./settings.ts";

async function main() {
	const settings = loadSettings();
	startHealthServer(settings.healthPort);

	const connection = await NativeConnection.connect({
		address: settings.temporalAddress,
		tls: settings.temporalApiKey ? {} : undefined,
		apiKey: settings.temporalApiKey,
	});

	const worker = await Worker.create({
		connection,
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

main().catch((error) => {
	console.error(error);
	process.exitCode = 1;
});

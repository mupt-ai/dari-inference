export interface Settings {
	appEnv: "dev" | "prod" | "test";
	healthPort: number;
	temporalAddress: string;
	temporalNamespace: string;
	temporalApiKey?: string;
	piKernelTemporalTaskQueue: string;
	sourceSnapshotStoreBackend: "memory" | "gcs";
	sourceSnapshotBucket?: string;
	piWorkflowSnapshotDir: string;
}

export function loadSettings(env: NodeJS.ProcessEnv = process.env): Settings {
	const appEnv = normalizeAppEnv(env.APP_ENV);
	const temporalAddress = requireEnv(env.TEMPORAL_ADDRESS, "TEMPORAL_ADDRESS");
	const temporalNamespace = requireEnv(
		env.TEMPORAL_NAMESPACE,
		"TEMPORAL_NAMESPACE",
	);
	const sourceSnapshotStoreBackend = normalizeStoreBackend(
		env.SOURCE_SNAPSHOT_STORE_BACKEND,
	);

	return {
		appEnv,
		healthPort: parsePositiveInt(env.HEALTH_PORT, 8080),
		temporalAddress,
		temporalNamespace,
		temporalApiKey: optionalEnv(env.TEMPORAL_API_KEY),
		piKernelTemporalTaskQueue:
			optionalEnv(env.PI_KERNEL_TEMPORAL_TASK_QUEUE) ??
			`dari-pi-kernel-${appEnv}`,
		sourceSnapshotStoreBackend,
		sourceSnapshotBucket:
			optionalEnv(env.SOURCE_SNAPSHOT_BUCKET) ??
			(sourceSnapshotStoreBackend === "gcs"
				? `dari-source-snapshots-${appEnv}`
				: undefined),
		piWorkflowSnapshotDir:
			optionalEnv(env.PI_WORKFLOW_SNAPSHOT_DIR) ??
			"/tmp/dari-pi-workflow-snapshots",
	};
}

function normalizeAppEnv(
	value: string | undefined,
): "dev" | "prod" | "test" {
	if (value === "dev" || value === "prod" || value === "test") {
		return value;
	}
	return "prod";
}

function normalizeStoreBackend(value: string | undefined): "memory" | "gcs" {
	if (value === "gcs") {
		return "gcs";
	}
	return "memory";
}

function parsePositiveInt(value: string | undefined, fallback: number): number {
	if (!value) {
		return fallback;
	}
	const parsed = Number.parseInt(value, 10);
	if (!Number.isFinite(parsed) || parsed <= 0) {
		throw new Error(`Expected a positive integer, got ${value}`);
	}
	return parsed;
}

function requireEnv(value: string | undefined, name: string): string {
	const normalized = optionalEnv(value);
	if (!normalized) {
		throw new Error(`${name} is required.`);
	}
	return normalized;
}

function optionalEnv(value: string | undefined): string | undefined {
	if (!value) {
		return undefined;
	}
	const normalized = value.trim();
	return normalized.length > 0 ? normalized : undefined;
}

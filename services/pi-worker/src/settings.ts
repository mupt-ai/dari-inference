export interface Settings {
	healthPort: number;
	temporalAddress: string;
	temporalNamespace: string;
	temporalApiKey?: string;
	piKernelTemporalTaskQueue: string;
	piWorkflowSnapshotStoreBackend: "memory" | "gcs";
	piWorkflowSnapshotBucket?: string;
}

export function loadSettings(env: NodeJS.ProcessEnv = process.env): Settings {
	const temporalAddress = requireEnv(env.TEMPORAL_ADDRESS, "TEMPORAL_ADDRESS");
	const temporalNamespace = requireEnv(
		env.TEMPORAL_NAMESPACE,
		"TEMPORAL_NAMESPACE",
	);
	const piWorkflowSnapshotStoreBackend = normalizeStoreBackend(
		env.PI_WORKFLOW_SNAPSHOT_STORE_BACKEND,
	);
	const piWorkflowSnapshotBucket = optionalEnv(env.PI_WORKFLOW_SNAPSHOT_BUCKET);
	if (
		piWorkflowSnapshotStoreBackend === "gcs" &&
		piWorkflowSnapshotBucket === undefined
	) {
		throw new Error(
			"PI_WORKFLOW_SNAPSHOT_BUCKET is required for gcs snapshot storage.",
		);
	}

	return {
		healthPort: parsePositiveInt(env.HEALTH_PORT, 8080),
		temporalAddress,
		temporalNamespace,
		temporalApiKey: optionalEnv(env.TEMPORAL_API_KEY),
		piKernelTemporalTaskQueue:
			optionalEnv(env.PI_KERNEL_TEMPORAL_TASK_QUEUE) ?? "dari-pi-kernel",
		piWorkflowSnapshotStoreBackend,
		piWorkflowSnapshotBucket,
	};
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

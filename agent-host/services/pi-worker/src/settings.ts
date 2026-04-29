export type PiWorkflowSnapshotStoreBackend = "filesystem" | "gcs";
export type PiProviderObjectStoreBackend = "filesystem" | "gcs";

export interface Settings {
	healthPort: number;
	temporalAddress: string;
	temporalNamespace: string;
	temporalApiKey?: string;
	piKernelTemporalTaskQueue: string;
	piWorkflowSnapshotStoreBackend: PiWorkflowSnapshotStoreBackend;
	piWorkflowSnapshotBucket?: string;
	piWorkflowSnapshotFilesystemRoot?: string;
	piRunnerTimeoutSeconds: number;
	piProviderObjectStoreBackend?: PiProviderObjectStoreBackend;
	piProviderObjectStoreBucket?: string;
	piProviderObjectStoreFilesystemRoot: string;
	dariManagedOpenrouterApiKey?: string;
	databaseUrl?: string;
	databaseHost?: string;
	databasePort: number;
	databaseName?: string;
	databaseUser?: string;
	databasePassword?: string;
	dariEnv: string;
	sentryDsn?: string;
	sentryRelease?: string;
	sentryTracesSampleRate: number;
}

export function loadSettings(env: NodeJS.ProcessEnv = process.env): Settings {
	const temporalAddress = requireEnv(env.TEMPORAL_ADDRESS, "TEMPORAL_ADDRESS");
	const temporalNamespace = requireEnv(
		env.TEMPORAL_NAMESPACE,
		"TEMPORAL_NAMESPACE",
	);
	const configuredSnapshotStoreBackend = optionalEnv(
		env.PI_WORKFLOW_SNAPSHOT_STORE_BACKEND,
	);
	const piWorkflowSnapshotBucket = optionalEnv(env.PI_WORKFLOW_SNAPSHOT_BUCKET);
	const piWorkflowSnapshotStoreBackend =
		configuredSnapshotStoreBackend === undefined
			? piWorkflowSnapshotBucket === undefined
				? undefined
				: "gcs"
			: parseSnapshotStoreBackend(configuredSnapshotStoreBackend);
	const piWorkflowSnapshotFilesystemRoot =
		optionalEnv(env.PI_WORKFLOW_SNAPSHOT_FILESYSTEM_ROOT) ??
		"/tmp/pi-workflow-snapshots";
	if (piWorkflowSnapshotStoreBackend === undefined) {
		throw new Error(
			"PI_WORKFLOW_SNAPSHOT_STORE_BACKEND is required unless PI_WORKFLOW_SNAPSHOT_BUCKET is set.",
		);
	}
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
		piWorkflowSnapshotFilesystemRoot:
			piWorkflowSnapshotStoreBackend === "filesystem"
				? piWorkflowSnapshotFilesystemRoot
				: undefined,
		piRunnerTimeoutSeconds: parsePositiveInt(env.PI_RUNNER_TIMEOUT_SECONDS, 1800),
		piProviderObjectStoreBackend: parseOptionalProviderObjectStoreBackend(
			optionalEnv(env.PI_PROVIDER_OBJECT_STORE_BACKEND) ?? optionalEnv(env.SOURCE_SNAPSHOT_STORE_BACKEND),
		),
		piProviderObjectStoreBucket:
			optionalEnv(env.PI_PROVIDER_OBJECT_STORE_BUCKET) ?? optionalEnv(env.FILE_BUCKET),
		piProviderObjectStoreFilesystemRoot:
			optionalEnv(env.PI_PROVIDER_OBJECT_STORE_FILESYSTEM_ROOT) ??
			optionalEnv(env.SOURCE_SNAPSHOT_FILESYSTEM_ROOT) ??
			"/tmp/agent-host-object-store",
		dariManagedOpenrouterApiKey:
			optionalEnv(env.DARI_MANAGED_OPENROUTER_API_KEY) ?? optionalEnv(env.OPENROUTER_API_KEY),
		databaseUrl: optionalEnv(env.DATABASE_URL),
		databaseHost: optionalEnv(env.DATABASE_HOST),
		databasePort: parsePositiveInt(env.DATABASE_PORT, 5432),
		databaseName: optionalEnv(env.DATABASE_NAME),
		databaseUser: optionalEnv(env.DATABASE_USER),
		databasePassword: optionalEnv(env.DATABASE_PASSWORD),
		dariEnv: optionalEnv(env.DARI_ENV) ?? "dev",
		sentryDsn: optionalEnv(env.SENTRY_DSN),
		sentryRelease: optionalEnv(env.SENTRY_RELEASE) ?? optionalEnv(env.GIT_SHA),
		sentryTracesSampleRate: parseRate(env.SENTRY_TRACES_SAMPLE_RATE, 0.1),
	};
}

function parseSnapshotStoreBackend(
	value: string,
): PiWorkflowSnapshotStoreBackend {
	if (value === "filesystem" || value === "gcs") {
		return value;
	}
	throw new Error(
		`Expected PI_WORKFLOW_SNAPSHOT_STORE_BACKEND to be filesystem or gcs, got ${value}`,
	);
}

function parseOptionalProviderObjectStoreBackend(
	value: string | undefined,
): PiProviderObjectStoreBackend | undefined {
	if (value === undefined) return undefined;
	if (value === "filesystem" || value === "gcs") return value;
	throw new Error(
		`Expected PI_PROVIDER_OBJECT_STORE_BACKEND to be filesystem or gcs, got ${value}`,
	);
}

function parseRate(value: string | undefined, fallback: number): number {
	if (!value) {
		return fallback;
	}
	const parsed = Number.parseFloat(value);
	if (!Number.isFinite(parsed) || parsed < 0 || parsed > 1) {
		throw new Error(
			`Expected a sample rate between 0 and 1, got ${value}`,
		);
	}
	return parsed;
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

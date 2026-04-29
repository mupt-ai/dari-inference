import { randomUUID } from "node:crypto";
import { mkdir, readFile, writeFile } from "node:fs/promises";
import { dirname, relative, resolve } from "node:path";
import { Storage } from "@google-cloud/storage";

import type { Settings } from "./settings.ts";

export interface PiWorkflowSnapshotRef {
	object_key: string;
	bucket?: string | null;
	schema_version: number;
}

export interface PiWorkflowSnapshotBundle {
	environment: Record<string, unknown>;
	sessionLog: Record<string, unknown>;
	workflowState: Record<string, unknown>;
	schemaVersion: number;
	/** Most recent non-empty terminalMessages observed during this turn.
	 * Pi emits terminalMessages on the step that sets terminalStatus, but the
	 * Python orchestrator only reads terminal_turn_result from the step that
	 * emits nextAction=failed|completed — which is often a later step that no
	 * longer carries terminalMessages. We persist it here so the final step
	 * can read the real error details. */
	lastTerminalMessages?: unknown[];
}

export interface SnapshotStore {
	readSnapshot(
		ref: PiWorkflowSnapshotRef,
	): Promise<PiWorkflowSnapshotBundle>;
	writeSnapshot(
		sessionId: string,
		bundle: PiWorkflowSnapshotBundle,
	): Promise<PiWorkflowSnapshotRef>;
}

export function buildSnapshotStore(settings: Settings): SnapshotStore {
	if (settings.piWorkflowSnapshotStoreBackend === "filesystem") {
		return new FileSystemSnapshotStore(
			settings.piWorkflowSnapshotFilesystemRoot ??
				"/tmp/pi-workflow-snapshots",
		);
	}
	if (settings.piWorkflowSnapshotStoreBackend === "gcs") {
		if (!settings.piWorkflowSnapshotBucket) {
			throw new Error(
				"PI_WORKFLOW_SNAPSHOT_BUCKET is required for gcs snapshot storage.",
			);
		}
		return new GcsSnapshotStore(settings.piWorkflowSnapshotBucket);
	}
	throw new Error(
		`Unsupported PI workflow snapshot store backend: ${settings.piWorkflowSnapshotStoreBackend}`,
	);
}

export function buildSnapshotObjectKey(
	sessionId: string,
	snapshotId: string = randomUUID(),
): string {
	const normalizedSessionId = sessionId.trim();
	if (!normalizedSessionId) {
		throw new Error("session_id must be non-empty.");
	}
	const normalizedSnapshotId = snapshotId.trim();
	if (!normalizedSnapshotId) {
		throw new Error("snapshot_id must be non-empty.");
	}
	return `session-runtimes/pi/${normalizedSessionId}/snapshots/${normalizedSnapshotId}.json`;
}

export function buildInMemorySnapshotStore(): SnapshotStore {
	return new MemorySnapshotStore();
}

class MemorySnapshotStore implements SnapshotStore {
	private readonly snapshots = new Map<string, PiWorkflowSnapshotBundle>();

	async readSnapshot(
		ref: PiWorkflowSnapshotRef,
	): Promise<PiWorkflowSnapshotBundle> {
		const snapshot = this.snapshots.get(ref.object_key);
		if (!snapshot) {
			throw new Error(`Unknown PI workflow snapshot ${ref.object_key}.`);
		}
		return decodeSnapshotBundle(JSON.stringify(snapshot));
	}

	async writeSnapshot(
		sessionId: string,
		bundle: PiWorkflowSnapshotBundle,
	): Promise<PiWorkflowSnapshotRef> {
		const objectKey = buildSnapshotObjectKey(sessionId);
		this.snapshots.set(objectKey, decodeSnapshotBundle(JSON.stringify(bundle)));
		return {
			bucket: null,
			object_key: objectKey,
			schema_version: bundle.schemaVersion,
		};
	}
}

class FileSystemSnapshotStore implements SnapshotStore {
	private readonly root: string;

	constructor(root: string) {
		this.root = resolve(root);
	}

	async readSnapshot(
		ref: PiWorkflowSnapshotRef,
	): Promise<PiWorkflowSnapshotBundle> {
		const payload = await readFile(this.pathForObjectKey(ref.object_key), "utf-8");
		return decodeSnapshotBundle(payload);
	}

	async writeSnapshot(
		sessionId: string,
		bundle: PiWorkflowSnapshotBundle,
	): Promise<PiWorkflowSnapshotRef> {
		const objectKey = buildSnapshotObjectKey(sessionId);
		const path = this.pathForObjectKey(objectKey);
		await mkdir(dirname(path), { recursive: true });
		await writeFile(path, JSON.stringify(bundle), "utf-8");
		return {
			bucket: null,
			object_key: objectKey,
			schema_version: bundle.schemaVersion,
		};
	}

	private pathForObjectKey(objectKey: string): string {
		const normalizedObjectKey = objectKey.trim();
		if (!normalizedObjectKey) {
			throw new Error("snapshot object_key must be non-empty.");
		}
		const path = resolve(this.root, ...normalizedObjectKey.split("/"));
		const rel = relative(this.root, path);
		if (rel === "" || rel === "." || rel.startsWith("..")) {
			throw new Error(`Invalid PI workflow snapshot path ${objectKey}.`);
		}
		return path;
	}
}

class GcsSnapshotStore implements SnapshotStore {
	private readonly storage = new Storage();

	constructor(private readonly bucketName: string) {}

	async readSnapshot(
		ref: PiWorkflowSnapshotRef,
	): Promise<PiWorkflowSnapshotBundle> {
		const [payload] = await this.storage
			.bucket(ref.bucket ?? this.bucketName)
			.file(ref.object_key)
			.download();
		return decodeSnapshotBundle(payload.toString("utf-8"));
	}

	async writeSnapshot(
		sessionId: string,
		bundle: PiWorkflowSnapshotBundle,
	): Promise<PiWorkflowSnapshotRef> {
		const objectKey = buildSnapshotObjectKey(sessionId);
		const file = this.storage.bucket(this.bucketName).file(objectKey);
		await file.save(JSON.stringify(bundle), {
			contentType: "application/json",
			resumable: false,
		});
		return {
			bucket: this.bucketName,
			object_key: objectKey,
			schema_version: bundle.schemaVersion,
		};
	}
}

function decodeSnapshotBundle(payload: string): PiWorkflowSnapshotBundle {
	const decoded = JSON.parse(payload);
	if (!decoded || typeof decoded !== "object") {
		throw new Error("PI workflow snapshot bundle must be a JSON object.");
	}
	return decoded as PiWorkflowSnapshotBundle;
}

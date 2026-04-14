import { mkdir, readFile, writeFile } from "node:fs/promises";
import { dirname, join } from "node:path";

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
	if (settings.sourceSnapshotStoreBackend === "gcs") {
		if (!settings.sourceSnapshotBucket) {
			throw new Error("SOURCE_SNAPSHOT_BUCKET is required for gcs snapshot storage.");
		}
		return new GcsSnapshotStore(settings.sourceSnapshotBucket);
	}
	return new FileSnapshotStore(settings.piWorkflowSnapshotDir);
}

export function buildSnapshotObjectKey(sessionId: string): string {
	const normalized = sessionId.trim();
	if (!normalized) {
		throw new Error("session_id must be non-empty.");
	}
	return `session-runtimes/pi/${normalized}/workflow-snapshot.json`;
}

class FileSnapshotStore implements SnapshotStore {
	constructor(private readonly rootDir: string) {}

	async readSnapshot(
		ref: PiWorkflowSnapshotRef,
	): Promise<PiWorkflowSnapshotBundle> {
		const path = join(this.rootDir, ref.object_key);
		const payload = await readFile(path, "utf-8");
		return decodeSnapshotBundle(payload);
	}

	async writeSnapshot(
		sessionId: string,
		bundle: PiWorkflowSnapshotBundle,
	): Promise<PiWorkflowSnapshotRef> {
		const objectKey = buildSnapshotObjectKey(sessionId);
		const path = join(this.rootDir, objectKey);
		await mkdir(dirname(path), { recursive: true });
		await writeFile(path, JSON.stringify(bundle), "utf-8");
		return {
			bucket: null,
			object_key: objectKey,
			schema_version: bundle.schemaVersion,
		};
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

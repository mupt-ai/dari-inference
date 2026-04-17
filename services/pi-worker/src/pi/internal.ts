import type { PiWorkflowSnapshotRef } from "../snapshot_store.ts";

export const SNAPSHOT_SCHEMA_VERSION = 1;
export const OPENAI_COMPATIBLE_PROVIDER = "openai";
export const OPENAI_COMPATIBLE_API = "openai-responses";
export const PROJECTED_READY_MARKER = ".ready";
export const PROJECTED_LOCK_TIMEOUT_MS = 10_000;
export const PROJECTED_LOCK_POLL_MS = 50;

export interface ManifestLlmConfig {
	model: string;
	base_url: string;
	api_key_secret: string;
}

export type PiWorkflowKernelInitializeRequest = {
	session_id: string;
	message_id: string;
	attempt: number;
	message_parts: unknown;
	version_runtime_metadata_json: unknown;
	manifest_json?: unknown;
	llm_config_json?: unknown;
	projected_skills_archive_base64?: string | null;
	projected_skills_root?: string | null;
	managed_custom_tools?: unknown;
	snapshot_ref?: PiWorkflowSnapshotRef | null;
};

export type PiWorkflowBootstrapContent =
	| {
			type: "text";
			text: string;
	  }
	| {
			type: "image";
			mimeType: string;
			bucket: string;
			storageKey: string;
			fileId: string;
	  };

export type PiWorkflowBootstrapMessage = {
	role: "user";
	content: PiWorkflowBootstrapContent[];
};

export function requireObject(value: unknown, name: string): Record<string, any> {
	if (!value || typeof value !== "object" || Array.isArray(value)) {
		throw new Error(`${name} must be an object.`);
	}
	return value as Record<string, any>;
}

export function requireArray(value: unknown, name: string): unknown[] {
	if (!Array.isArray(value)) {
		throw new Error(`${name} must be an array.`);
	}
	return value;
}

export function requireString(value: unknown, name: string): string {
	if (typeof value !== "string" || value.length === 0) {
		throw new Error(`${name} must be a non-empty string.`);
	}
	return value;
}

export function optionalString(value: unknown): string | null {
	return typeof value === "string" && value.length > 0 ? value : null;
}

export function optionalInteger(value: unknown): number | null {
	return Number.isInteger(value) ? Number(value) : null;
}

export function requireRelativeWorkspacePath(value: unknown): string {
	const path = requireString(value, "messagePart.workspace_path");
	const segments = path.split("/");
	if (path.startsWith("/") || segments.some((segment) => segment === "" || segment === "..")) {
		throw new Error("messagePart.workspace_path must stay within the workspace.");
	}
	return path;
}

export const SNAPSHOT_SCHEMA_VERSION = 1;
export const OPENAI_COMPATIBLE_PROVIDER = "openai";
export const OPENAI_COMPATIBLE_API = "openai-responses";
export const PROJECTED_READY_MARKER = ".ready";
export const PROJECTED_LOCK_TIMEOUT_MS = 10_000;
export const PROJECTED_LOCK_POLL_MS = 50;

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

export const SNAPSHOT_SCHEMA_VERSION = 1;
export const OPENAI_COMPATIBLE_PROVIDER = "openrouter";
export const OPENAI_COMPATIBLE_API = "openai-completions";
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

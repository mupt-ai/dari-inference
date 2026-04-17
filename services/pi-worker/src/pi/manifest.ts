import { getModel } from "@mariozechner/pi-ai";

import {
	OPENAI_COMPATIBLE_API,
	OPENAI_COMPATIBLE_PROVIDER,
	optionalInteger,
	optionalString,
	requireObject,
	requireRelativeWorkspacePath,
	requireString,
	type ManifestLlmConfig,
	type PiWorkflowBootstrapContent,
	type PiWorkflowBootstrapMessage,
} from "./internal.ts";

export function buildInitialWorkflowInput(
	messageParts: unknown,
	environment: Record<string, unknown>,
): PiWorkflowBootstrapMessage[] {
	if (!Array.isArray(messageParts)) {
		throw new Error("Managed PI runtime message parts must be a list.");
	}
	const content: PiWorkflowBootstrapContent[] = [];
	const supportsImages = modelSupportsImageInput(environment.model);
	for (const part of messageParts) {
		const typedPart = requireObject(part, "messagePart");
		switch (typedPart.type) {
			case "text":
				if (typeof typedPart.text === "string" && typedPart.text.length > 0) {
					content.push({ type: "text", text: typedPart.text });
				}
				break;
			case "file":
				content.push({
					type: "text",
					text: renderAttachmentReference(typedPart, "file"),
				});
				break;
			case "image":
				if (!supportsImages) {
					throw new Error(
						`Managed PI runtime model ${resolveModelId(environment.model) ?? "unknown"} does not support image input.`,
					);
				}
				content.push({
					type: "text",
					text: renderAttachmentReference(typedPart, "image"),
				});
				content.push({
					type: "image",
					mimeType: requireString(typedPart.mimeType, "messagePart.mimeType"),
					bucket: requireString(typedPart.bucket, "messagePart.bucket"),
					storageKey: requireString(
						typedPart.storage_key,
						"messagePart.storage_key",
					),
					fileId: requireString(typedPart.file_id, "messagePart.file_id"),
				});
				break;
			default:
				throw new Error(
					`Managed PI runtime does not support part type ${String(typedPart.type)}.`,
				);
		}
	}
	if (content.length === 0) {
		content.push({ type: "text", text: "" });
	}
	return [{ role: "user", content }];
}

export function applyManifestLlmConfig(
	environment: Record<string, unknown>,
	llmConfigJson: unknown,
) {
	const llm = parseManifestLlmConfig(llmConfigJson);
	if (!llm) {
		return;
	}
	const currentModel =
		environment.model &&
		typeof environment.model === "object" &&
		!Array.isArray(environment.model)
			? (environment.model as Record<string, unknown>)
			: {};
	const resolvedModel = getModel(OPENAI_COMPATIBLE_PROVIDER, llm.model);
	environment.model = {
		...(resolvedModel ? { ...resolvedModel } : currentModel),
		input:
			resolvedModel?.input ??
			(typeof currentModel.id === "string" &&
			currentModel.id === llm.model &&
			Array.isArray(currentModel.input)
				? currentModel.input
				: ["text"]),
		provider: OPENAI_COMPATIBLE_PROVIDER,
		api: OPENAI_COMPATIBLE_API,
		id: llm.model,
		baseUrl: llm.base_url,
	};
}

function parseManifestLlmConfig(llmConfigJson: unknown): ManifestLlmConfig | null {
	if (
		!llmConfigJson ||
		typeof llmConfigJson !== "object" ||
		Array.isArray(llmConfigJson)
	) {
		return null;
	}
	const llmConfig = llmConfigJson as Record<string, unknown>;
	return {
		model: requireString(llmConfig.model, "llm.model"),
		base_url: requireString(llmConfig.base_url, "llm.base_url"),
		api_key_secret: requireString(llmConfig.api_key_secret, "llm.api_key_secret"),
	};
}

function renderAttachmentReference(
	part: Record<string, unknown>,
	kind: "file" | "image",
): string {
	const fileId = requireString(part.file_id, "messagePart.file_id");
	const filename = requireString(part.filename, "messagePart.filename");
	const workspacePath = requireRelativeWorkspacePath(part.workspace_path);
	const contentType = optionalString(part.content_type);
	const sizeBytes = optionalInteger(part.size_bytes);
	const lines = [
		kind === "image"
			? "Attached image available in the workspace."
			: "Attached file available in the workspace.",
		`file_id: ${fileId}`,
		`filename: ${filename}`,
		`workspace_path: ${workspacePath}`,
	];
	if (contentType) {
		lines.push(`content_type: ${contentType}`);
	}
	if (sizeBytes !== null) {
		lines.push(`size_bytes: ${sizeBytes}`);
	}
	if (kind === "image") {
		lines.push("This image is also included as native image input.");
	}
	return lines.join("\n");
}

function modelSupportsImageInput(model: unknown): boolean {
	if (!model || typeof model !== "object" || Array.isArray(model)) {
		return false;
	}
	const input = (model as Record<string, unknown>).input;
	return Array.isArray(input) && input.includes("image");
}

function resolveModelId(model: unknown): string | null {
	if (!model || typeof model !== "object" || Array.isArray(model)) {
		return null;
	}
	const id = (model as Record<string, unknown>).id;
	return typeof id === "string" && id.length > 0 ? id : null;
}

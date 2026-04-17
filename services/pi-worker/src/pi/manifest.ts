import { getModel } from "@mariozechner/pi-ai";

import {
	OPENAI_COMPATIBLE_API,
	OPENAI_COMPATIBLE_PROVIDER,
	type PiWorkflowBootstrapContent,
	type PiWorkflowBootstrapMessage,
} from "./internal.ts";
import {
	LlmConfigSchema,
	MessagePartSchema,
	type FileMessagePart,
	type ImageMessagePart,
} from "./schemas.ts";

export function buildInitialWorkflowInput(
	messageParts: unknown,
	environment: Record<string, unknown>,
): PiWorkflowBootstrapMessage[] {
	if (!Array.isArray(messageParts)) {
		throw new Error("Managed PI runtime message parts must be a list.");
	}
	const content: PiWorkflowBootstrapContent[] = [];
	const supportsImages = modelSupportsImageInput(environment.model);
	for (const rawPart of messageParts) {
		const part = MessagePartSchema.parse(rawPart);
		switch (part.type) {
			case "text":
				if (part.text && part.text.length > 0) {
					content.push({ type: "text", text: part.text });
				}
				break;
			case "file":
				content.push({
					type: "text",
					text: renderAttachmentReference(part, "file"),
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
					text: renderAttachmentReference(part, "image"),
				});
				content.push({
					type: "image",
					mimeType: part.mimeType,
					bucket: part.bucket,
					storageKey: part.storage_key,
					fileId: part.file_id,
				});
				break;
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
	const parsed = LlmConfigSchema.safeParse(llmConfigJson);
	if (!parsed.success) {
		return;
	}
	const llm = parsed.data;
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

function renderAttachmentReference(
	part: FileMessagePart | ImageMessagePart,
	kind: "file" | "image",
): string {
	const lines = [
		kind === "image"
			? "Attached image available in the workspace."
			: "Attached file available in the workspace.",
		`file_id: ${part.file_id}`,
		`filename: ${part.filename}`,
		`workspace_path: ${part.workspace_path}`,
	];
	if (part.content_type) {
		lines.push(`content_type: ${part.content_type}`);
	}
	if (typeof part.size_bytes === "number") {
		lines.push(`size_bytes: ${part.size_bytes}`);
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

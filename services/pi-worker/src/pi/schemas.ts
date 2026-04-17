import { z } from "zod";

const SKILL_FILE_ERROR =
	"manifest skill_file must be a relative path ending in SKILL.md with no '.'/'..' segments.";
const WORKSPACE_PATH_ERROR = "messagePart.workspace_path must stay within the workspace.";

function isRelativeWorkspacePath(value: string): boolean {
	if (value.startsWith("/")) return false;
	return !value.split("/").some((segment) => segment === "" || segment === "..");
}

function isValidSkillFilePath(value: string): boolean {
	if (value.startsWith("/")) return false;
	const parts = value.split("/");
	if (parts.some((part) => part === "" || part === "." || part === "..")) return false;
	return parts.at(-1) === "SKILL.md";
}

export const SnapshotRefSchema = z.object({
	object_key: z.string(),
	bucket: z.string().nullish(),
	schema_version: z.number(),
});

export const ManagedCustomToolSchema = z.object({
	name: z.string().min(1),
	description: z.string().min(1),
	input_schema_json: z.record(z.unknown()),
});

export const LlmConfigSchema = z.object({
	model: z.string().min(1),
	base_url: z.string().min(1),
	api_key_secret: z.string().min(1),
});

const AttachmentBaseFields = {
	file_id: z.string().min(1),
	filename: z.string().min(1),
	workspace_path: z.string().min(1).refine(isRelativeWorkspacePath, WORKSPACE_PATH_ERROR),
	content_type: z.string().optional(),
	size_bytes: z.number().int().optional(),
};

const TextPartSchema = z.object({
	type: z.literal("text"),
	text: z.string().optional(),
});

const FilePartSchema = z.object({
	type: z.literal("file"),
	...AttachmentBaseFields,
});

const ImagePartSchema = z.object({
	type: z.literal("image"),
	...AttachmentBaseFields,
	mimeType: z.string().min(1),
	bucket: z.string().min(1),
	storage_key: z.string().min(1),
});

export const MessagePartSchema = z.discriminatedUnion("type", [
	TextPartSchema,
	FilePartSchema,
	ImagePartSchema,
]);

export type MessagePart = z.infer<typeof MessagePartSchema>;
export type FileMessagePart = z.infer<typeof FilePartSchema>;
export type ImageMessagePart = z.infer<typeof ImagePartSchema>;

export const ManifestSkillSchema = z
	.object({
		skill_file: z.string().refine(isValidSkillFilePath, SKILL_FILE_ERROR),
	})
	.passthrough();

export const ManifestSchema = z
	.object({
		skills: z.array(ManifestSkillSchema).optional(),
	})
	.passthrough();

export const InitializeRequestSchema = z.object({
	session_id: z.string().min(1),
	message_id: z.string().min(1),
	attempt: z.number().int(),
	message_parts: z.array(z.unknown()),
	version_runtime_metadata_json: z.unknown(),
	manifest_json: z.unknown().optional(),
	llm_config_json: z.unknown().optional(),
	projected_skills_archive_base64: z.string().nullish(),
	projected_skills_root: z.string().nullish(),
	managed_custom_tools: z.array(ManagedCustomToolSchema).nullish(),
	snapshot_ref: SnapshotRefSchema.nullish(),
});

export type InitializeRequest = z.infer<typeof InitializeRequestSchema>;

export const StepRequestSchema = z.object({
	state: z.object({
		session_id: z.string().min(1),
		message_id: z.string().min(1),
		attempt: z.number().int(),
		snapshot_ref: SnapshotRefSchema,
	}),
	command_json: z.unknown(),
});

export type StepRequest = z.infer<typeof StepRequestSchema>;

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
export type ManagedCustomTool = z.infer<typeof ManagedCustomToolSchema>;

export const ManagedSkillSchema = z.object({
	name: z.string().min(1),
	description: z.string().min(1),
	location: z.string().min(1),
	base_dir: z.string().min(1),
	content: z.string(),
	disable_model_invocation: z.boolean().optional(),
});
export type ManagedSkill = z.infer<typeof ManagedSkillSchema>;

export const LlmConfigSchema = z.object({
	model: z.string().min(1),
	base_url: z.string().min(1),
	api_key_secret: z.string().min(1),
});
export type LlmConfig = z.infer<typeof LlmConfigSchema>;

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
export type ManifestSkill = z.infer<typeof ManifestSkillSchema>;

export const ManifestSchema = z
	.object({
		skills: z.array(ManifestSkillSchema).optional(),
	})
	.passthrough();

const ResourceFileSchema = z.object({
	path: z.string().optional(),
	content: z.string().optional(),
});

const ManagedResourcesSchema = z
	.object({
		system_prompt: z.string().optional(),
		tool_profile: z
			.object({
				builtin_tools: z.array(z.string()).optional(),
			})
			.optional(),
		files: z.array(ResourceFileSchema).optional(),
	})
	.passthrough();

const AgentHostMetadataSchema = z
	.object({
		execution_backend: z.string().optional(),
		managed_resources: ManagedResourcesSchema.optional(),
	})
	.passthrough();

export const RuntimeMetadataSchema = z
	.object({
		agent_host: AgentHostMetadataSchema.optional(),
	})
	.passthrough();
export type RuntimeMetadata = z.infer<typeof RuntimeMetadataSchema>;

export const InitializeRequestSchema = z.object({
	session_id: z.string().min(1),
	message_id: z.string().min(1),
	attempt: z.number().int(),
	message_parts: z.array(MessagePartSchema),
	version_runtime_metadata_json: RuntimeMetadataSchema.nullish(),
	manifest_json: ManifestSchema.nullish(),
	llm_config_json: LlmConfigSchema.nullish(),
	managed_skills: z.array(ManagedSkillSchema).nullish(),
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

const OpaqueObjectSchema = z.record(z.unknown());

export const EnvironmentSnapshotSchema = OpaqueObjectSchema;
export const SessionLogSnapshotSchema = OpaqueObjectSchema;
export const WorkflowStateSnapshotSchema = OpaqueObjectSchema;

const ToolExecutionRequestSchema = z
	.object({
		toolCallId: z.string().min(1),
		toolName: z.string().min(1),
		rawArguments: z.unknown().optional(),
		args: z.unknown().optional(),
	})
	.passthrough();

const PreparedRequestSchema = z
	.object({
		model: OpaqueObjectSchema,
		context: OpaqueObjectSchema,
		options: OpaqueObjectSchema,
	})
	.passthrough();

const WorkflowStateWithStatusSchema = z
	.object({
		terminalStatus: z.string().optional(),
	})
	.passthrough();

export const StepResultSchema = z
	.object({
		state: WorkflowStateWithStatusSchema,
		sessionLog: SessionLogSnapshotSchema.optional(),
		nextAction: z.string().min(1),
		toolExecutionRequests: z.array(ToolExecutionRequestSchema).optional().default([]),
		preparedProviderRequest: PreparedRequestSchema.nullish(),
		preparedCompactionRequest: PreparedRequestSchema.nullish(),
		terminalMessages: z.array(z.unknown()).optional().default([]),
		coreEvents: z.array(z.unknown()).optional().default([]),
		sessionEvents: z.array(z.unknown()).optional().default([]),
		sessionOps: z.array(z.unknown()).optional().default([]),
	})
	.passthrough();

export type StepResult = z.infer<typeof StepResultSchema>;
export type ToolExecutionRequest = z.infer<typeof ToolExecutionRequestSchema>;

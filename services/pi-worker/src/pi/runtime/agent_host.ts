import { getModel } from "@mariozechner/pi-ai";

import {
	buildAgentHostSystemPrompt,
	buildManagedRuntimeConfigPayload,
} from "./managed_config.ts";
import type { InitializeRequest, RuntimeMetadata } from "../schemas.ts";

const DEFAULT_MODEL_PROVIDER = "openai";
const DEFAULT_MODEL_ID = "gpt-5.4";

const AGENT_HOST_MANAGED_CWD = "/dari/agent-host";

export interface BootstrapEnvironmentInput {
	systemPrompt: string;
	builtinTools: string[];
	customTools: Array<{
		name: string;
		label: string;
		description: string;
		parameters: Record<string, unknown>;
	}>;
	skills: Array<{
		name: string;
		description: string;
		location: string;
		baseDir: string;
		content: string;
		disableModelInvocation?: boolean;
	}>;
	agentsFiles: Array<{ path: string; content: string }>;
	promptTemplates: Array<{ name: string; content: string; description?: string }>;
	cwd: string;
	model?: unknown;
}

export function buildBootstrapEnvironmentInput(
	request: InitializeRequest,
): BootstrapEnvironmentInput {
	const runtimeMetadata = request.version_runtime_metadata_json ?? null;
	const configPayload = buildManagedRuntimeConfigPayload(runtimeMetadata);
	const defaultModel = getModel(DEFAULT_MODEL_PROVIDER, DEFAULT_MODEL_ID);
	if (!defaultModel) {
		throw new Error(
			`Built-in model ${DEFAULT_MODEL_PROVIDER}/${DEFAULT_MODEL_ID} is not available.`,
		);
	}

	return {
		systemPrompt: buildAgentHostSystemPrompt(configPayload.systemPrompt),
		builtinTools: configPayload.toolProfile.builtinTools,
		customTools: (request.managed_custom_tools ?? []).map((tool) => ({
			name: tool.name,
			label: tool.name,
			description: tool.description,
			parameters: tool.input_schema_json,
		})),
		skills: (request.managed_skills ?? []).map((skill) => ({
			name: skill.name,
			description: skill.description,
			location: skill.location,
			baseDir: skill.base_dir,
			content: skill.content,
			disableModelInvocation: skill.disable_model_invocation ?? false,
		})),
		agentsFiles: extractAgentsFiles(runtimeMetadata),
		promptTemplates: extractPromptTemplates(runtimeMetadata),
		cwd: AGENT_HOST_MANAGED_CWD,
		model: defaultModel,
	};
}

function extractAgentsFiles(
	runtimeMetadata: RuntimeMetadata | null,
): Array<{ path: string; content: string }> {
	const files = runtimeMetadata?.agent_host?.managed_resources?.files ?? [];
	const agentsFiles: Array<{ path: string; content: string }> = [];
	for (const file of files) {
		const path = (file.path ?? "").trim();
		if (path === "AGENTS.md") {
			agentsFiles.push({ path, content: file.content ?? "" });
		}
	}
	return agentsFiles;
}

function extractPromptTemplates(
	runtimeMetadata: RuntimeMetadata | null,
): Array<{ name: string; content: string; description?: string }> {
	const files = runtimeMetadata?.agent_host?.managed_resources?.files ?? [];
	const templates: Array<{ name: string; content: string }> = [];
	const seen = new Set<string>();
	for (const file of files) {
		const path = (file.path ?? "").trim();
		if (!path.startsWith("prompts/")) {
			continue;
		}
		const base = path.slice("prompts/".length);
		const name = base.replace(/\.[^./]+$/, "");
		if (!name || seen.has(name)) {
			continue;
		}
		seen.add(name);
		templates.push({ name, content: file.content ?? "" });
	}
	return templates;
}

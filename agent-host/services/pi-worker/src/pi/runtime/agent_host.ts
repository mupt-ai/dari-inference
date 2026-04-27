import { getModel } from "@mariozechner/pi-ai";
import {
	createBashToolDefinition,
	createEditToolDefinition,
	createFindToolDefinition,
	createGrepToolDefinition,
	createLsToolDefinition,
	createReadToolDefinition,
	createWriteToolDefinition,
} from "@mupt-ai/pi-coding-agent";

import { buildManagedRuntimeConfigPayload } from "./managed_config.ts";
import type { InitializeRequest } from "../schemas.ts";

const DEFAULT_MODEL_PROVIDER = "openai";
const DEFAULT_MODEL_ID = "gpt-5.4";

const AGENT_HOST_MANAGED_CWD = "/workspace";

const AGENT_HOST_INTRO =
	"You are an expert AI agent running inside Agent Host, a managed agent runtime. " +
	"You help the user by reading files, running commands, editing code, and writing new files.";

const BASE_GUIDELINES: readonly string[] = [
	"Treat managed resource files as immutable version-owned inputs and use the workspace for mutable task state.",
	"Be concise in your responses.",
	"Show file paths clearly when working with files.",
];

export interface BootstrapEnvironmentInput {
	systemPrompt: string;
	appendSystemPrompt?: string[];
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
	cwd: string;
	model?: unknown;
}

export function buildBootstrapEnvironmentInput(
	request: InitializeRequest,
): BootstrapEnvironmentInput {
	const configPayload = buildManagedRuntimeConfigPayload(
		request.version_runtime_metadata_json ?? null,
	);
	const defaultModel = getModel(DEFAULT_MODEL_PROVIDER, DEFAULT_MODEL_ID);
	if (!defaultModel) {
		throw new Error(
			`Built-in model ${DEFAULT_MODEL_PROVIDER}/${DEFAULT_MODEL_ID} is not available.`,
		);
	}

	const manifestPrompt = configPayload.systemPrompt?.trim();

	return {
		systemPrompt: buildAgentHostBaseSystemPrompt(
			configPayload.toolProfile.builtinTools,
		),
		appendSystemPrompt:
			manifestPrompt && manifestPrompt.length > 0
				? [manifestPrompt]
				: undefined,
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
		agentsFiles: configPayload.agentsMd
			? [{ path: "AGENTS.md", content: configPayload.agentsMd }]
			: [],
		cwd: AGENT_HOST_MANAGED_CWD,
		model: defaultModel,
	};
}

/**
 * Mirrors pi's native `buildSystemPrompt` shape (intro + Available tools +
 * Guidelines) using pi's exported tool prompt snippets, without referencing
 * pi-the-harness docs. Custom tools and skills are appended by pi downstream
 * when it assembles the final prompt.
 */
function buildAgentHostBaseSystemPrompt(builtinTools: string[]): string {
	const toolLines: string[] = [];
	for (const name of builtinTools) {
		const snippet = getBuiltinToolSnippet(name);
		if (snippet) {
			toolLines.push(`- ${name}: ${snippet}`);
		}
	}
	const toolsList = toolLines.length > 0 ? toolLines.join("\n") : "(none)";

	const guidelines = buildToolAwareGuidelines(builtinTools);

	return `${AGENT_HOST_INTRO}

Available tools:
${toolsList}

In addition to the tools above, you may have access to other custom tools depending on the project.

Guidelines:
${guidelines.map((g) => `- ${g}`).join("\n")}`;
}

function getBuiltinToolSnippet(name: string): string | undefined {
	const definitions: Record<string, { promptSnippet?: string }> = {
		read: createReadToolDefinition(AGENT_HOST_MANAGED_CWD),
		bash: createBashToolDefinition(AGENT_HOST_MANAGED_CWD),
		edit: createEditToolDefinition(AGENT_HOST_MANAGED_CWD),
		write: createWriteToolDefinition(AGENT_HOST_MANAGED_CWD),
		grep: createGrepToolDefinition(AGENT_HOST_MANAGED_CWD),
		find: createFindToolDefinition(AGENT_HOST_MANAGED_CWD),
		ls: createLsToolDefinition(AGENT_HOST_MANAGED_CWD),
	};
	return definitions[name]?.promptSnippet;
}

function buildToolAwareGuidelines(tools: string[]): string[] {
	const guidelines: string[] = [];
	const seen = new Set<string>();
	const add = (line: string) => {
		if (!seen.has(line)) {
			seen.add(line);
			guidelines.push(line);
		}
	};

	const has = (name: string) => tools.includes(name);
	if (has("bash") && !has("grep") && !has("find") && !has("ls")) {
		add("Use bash for file operations like ls, rg, find.");
	} else if (has("bash") && (has("grep") || has("find") || has("ls"))) {
		add(
			"Prefer grep/find/ls tools over bash for file exploration (faster, respects .gitignore).",
		);
	}
	for (const line of BASE_GUIDELINES) {
		add(line);
	}
	return guidelines;
}

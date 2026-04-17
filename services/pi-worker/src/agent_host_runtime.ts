import { existsSync, readFileSync } from "node:fs";
import { isAbsolute, join } from "node:path";

import { getModel, Type } from "@mariozechner/pi-ai";
import {
	createBashTool,
	createEditTool,
	createFindTool,
	createGrepTool,
	createLsTool,
	createReadTool,
	createSessionStepRuntime,
	createWriteTool,
	type SessionStepRuntime,
	type Tool,
} from "@mupt-ai/pi-coding-agent";
import {
	AuthStorage,
	DefaultResourceLoader,
	ModelRegistry,
	SessionManager,
	SettingsManager,
} from "@mupt-ai/pi-coding-agent";

import {
	buildAgentHostSystemPrompt,
	type ManagedRuntimeConfigPayload,
} from "./managed_runtime_config.ts";

const DEFAULT_BUILTIN_TOOLS = ["read", "bash", "edit", "write"] as const;
const RESOURCE_ROOT_RELATIVE_PATH = ".dari/agent-resources";
const DEFAULT_MODEL_PROVIDER = "openai";
const DEFAULT_MODEL_ID = "gpt-5.4";

const builtinToolFactories = {
	read: createReadTool,
	bash: createBashTool,
	edit: createEditTool,
	write: createWriteTool,
	grep: createGrepTool,
	find: createFindTool,
	ls: createLsTool,
} as const;

type BuiltinToolName = keyof typeof builtinToolFactories;

interface ManagedRuntimeConfig
	extends Pick<
		ManagedRuntimeConfigPayload,
		"toolProfile" | "systemPrompt" | "customTools"
	> {
	skillPaths?: string[];
}

export interface CreateAgentHostSessionStepRuntimeOptions {
	cwd: string;
	agentDir: string;
	sessionManager?: unknown;
}

export async function createAgentHostSessionStepRuntime(
	options: CreateAgentHostSessionStepRuntimeOptions,
): Promise<SessionStepRuntime> {
	const { cwd, agentDir } = options;
	const resourceRoot = join(cwd, RESOURCE_ROOT_RELATIVE_PATH);
	const runtimeConfig = loadManagedRuntimeConfig(resourceRoot);
	const authStorage = AuthStorage.inMemory();
	const modelRegistry = ModelRegistry.inMemory(authStorage);
	const model = getModel(DEFAULT_MODEL_PROVIDER, DEFAULT_MODEL_ID);
	if (!model) {
		throw new Error(
			`Built-in model ${DEFAULT_MODEL_PROVIDER}/${DEFAULT_MODEL_ID} is not available.`,
		);
	}
	const settingsManager = SettingsManager.inMemory();
	const sessionManager =
		options.sessionManager ?? SessionManager.inMemory();

	const skillPaths = resolveManagedSkillPaths(resourceRoot, runtimeConfig);
	const promptPaths = resolveResourcePaths(resourceRoot, "prompts");
	const resourceLoader = new DefaultResourceLoader({
		cwd,
		agentDir,
		settingsManager,
		noExtensions: true,
		noSkills: true,
		noPromptTemplates: true,
		noThemes: true,
		additionalSkillPaths: skillPaths,
		additionalPromptTemplatePaths: promptPaths,
		agentsFilesOverride: () => ({ agentsFiles: loadManagedAgentsFiles(resourceRoot) }),
		systemPrompt: buildAgentHostSystemPrompt(runtimeConfig.systemPrompt),
	});
	await resourceLoader.reload();

	return createSessionStepRuntime({
		cwd,
		agentDir,
		authStorage,
		model,
		modelRegistry,
		providerExecutionMode: "external",
		settingsManager,
		sessionManager,
		resourceLoader,
		tools: createManagedTools(cwd, runtimeConfig.toolProfile?.builtinTools),
		customTools: createManagedCustomTools(runtimeConfig.customTools),
	});
}

function loadManagedRuntimeConfig(resourceRoot: string): ManagedRuntimeConfig {
	const configPath = join(resourceRoot, "runtime-config.json");
	if (!existsSync(configPath)) {
		return {};
	}

	const raw = readFileSync(configPath, "utf-8");
	const parsed = JSON.parse(raw);
	if (!parsed || typeof parsed !== "object") {
		throw new Error("Agent Host runtime config must be a JSON object.");
	}
	const config = parsed as ManagedRuntimeConfig;
	if (
		config.skillPaths !== undefined &&
		(!Array.isArray(config.skillPaths) ||
			config.skillPaths.some((value) => typeof value !== "string"))
	) {
		throw new Error("Agent Host runtime config skillPaths must be a string array.");
	}
	if (config.customTools !== undefined && !Array.isArray(config.customTools)) {
		throw new Error("Agent Host runtime config customTools must be an array.");
	}
	for (const tool of config.customTools ?? []) {
		if (!tool || typeof tool !== "object" || Array.isArray(tool)) {
			throw new Error("Agent Host runtime config customTools entries must be objects.");
		}
		if (
			typeof (tool as { name?: unknown }).name !== "string" ||
			!(tool as { name: string }).name.trim()
		) {
			throw new Error("Agent Host runtime config customTools entries must have a non-empty string name.");
		}
		if (
			typeof (tool as { description?: unknown }).description !== "string" ||
			!(tool as { description: string }).description.trim()
		) {
			throw new Error(
				"Agent Host runtime config customTools entries must have a non-empty string description.",
			);
		}
		const inputSchema = (tool as { inputSchema?: unknown }).inputSchema;
		if (!inputSchema || typeof inputSchema !== "object" || Array.isArray(inputSchema)) {
			throw new Error(
				"Agent Host runtime config customTools entries must have an object inputSchema.",
			);
		}
	}
	return config;
}

function createManagedTools(cwd: string, configuredNames?: string[]): Tool[] {
	const requestedNames =
		configuredNames && configuredNames.length > 0
			? configuredNames
			: [...DEFAULT_BUILTIN_TOOLS];
	const selectedNames: BuiltinToolName[] = [];
	for (const name of requestedNames) {
		if (!(name in builtinToolFactories)) {
			throw new Error(`Unsupported managed builtin tool: ${name}`);
		}
		if (!selectedNames.includes(name as BuiltinToolName)) {
			selectedNames.push(name as BuiltinToolName);
		}
	}

	return selectedNames.map((name) => builtinToolFactories[name](cwd));
}

function createManagedCustomTools(
	configuredTools?: ManagedRuntimeConfig["customTools"],
) {
	if (!configuredTools || configuredTools.length === 0) {
		return [];
	}
	const resolved = [];
	const seen = new Set<string>();
	for (const tool of configuredTools) {
		const name = tool.name.trim();
		if (seen.has(name)) {
			continue;
		}
		seen.add(name);
		resolved.push({
			name,
			label: name,
			description: tool.description,
			parameters: Type.Unsafe(tool.inputSchema),
			execute: async () => {
				throw new Error(
					"Managed custom tools must run through the external Agent Host tool execution boundary.",
				);
			},
		});
	}
	return resolved;
}

function resolveResourcePaths(resourceRoot: string, child: string): string[] {
	const path = join(resourceRoot, child);
	return existsSync(path) ? [path] : [];
}

export function resolveManagedSkillPaths(
	resourceRoot: string,
	runtimeConfig: ManagedRuntimeConfig,
): string[] {
	const resolved: string[] = [];
	for (const configuredPath of runtimeConfig.skillPaths ?? []) {
		const normalized = configuredPath.trim();
		if (!normalized) {
			continue;
		}
		if (!isAbsolute(normalized)) {
			throw new Error("Agent Host runtime config skillPaths entries must be absolute paths.");
		}
		if (!resolved.includes(normalized)) {
			resolved.push(normalized);
		}
	}
	for (const fallbackPath of resolveResourcePaths(resourceRoot, "skills")) {
		if (!resolved.includes(fallbackPath)) {
			resolved.push(fallbackPath);
		}
	}
	return resolved;
}

function loadManagedAgentsFiles(
	resourceRoot: string,
): Array<{ path: string; content: string }> {
	const agentsPath = join(resourceRoot, "AGENTS.md");
	if (!existsSync(agentsPath)) {
		return [];
	}
	return [
		{
			path: agentsPath,
			content: readFileSync(agentsPath, "utf-8"),
		},
	];
}

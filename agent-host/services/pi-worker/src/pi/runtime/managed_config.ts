import type { RuntimeMetadata } from "../schemas.ts";

export const DEFAULT_MANAGED_RUNTIME_BUILTIN_TOOLS = [
	"read",
	"bash",
	"edit",
	"write",
] as const;

export const AGENT_HOST_BASE_SYSTEM_PROMPT = `You are an expert AI agent running inside Agent Host, a managed agent runtime.

Use the available tools when they are the most reliable way to inspect files, run commands, or make changes.
Do not assume repository-local configuration files exist unless they are provided in the managed resource bundle.
Treat managed resource files as immutable version-owned inputs and use the workspace for mutable task state.
Be concise in your responses and show file paths clearly when working with files.`;

export interface ManagedCustomToolPayload {
	name: string;
	description: string;
	inputSchema: Record<string, unknown>;
}

export interface ManagedRuntimeConfigPayload {
	executionBackend: string;
	toolProfile: {
		builtinTools: string[];
	};
	systemPrompt?: string;
	customTools?: ManagedCustomToolPayload[];
}

export function buildAgentHostSystemPrompt(
	managedSystemPrompt?: string,
): string {
	if (!managedSystemPrompt || managedSystemPrompt.trim().length === 0) {
		return AGENT_HOST_BASE_SYSTEM_PROMPT;
	}
	return `${AGENT_HOST_BASE_SYSTEM_PROMPT}\n\n${managedSystemPrompt}`;
}

export function buildManagedRuntimeConfigPayload(
	runtimeMetadata: RuntimeMetadata | null | undefined,
): ManagedRuntimeConfigPayload {
	const agentHost = runtimeMetadata?.agent_host;
	const managedResources = agentHost?.managed_resources;

	return {
		executionBackend: agentHost?.execution_backend ?? "worker",
		toolProfile: {
			builtinTools:
				managedResources?.tool_profile?.builtin_tools ??
				[...DEFAULT_MANAGED_RUNTIME_BUILTIN_TOOLS],
		},
		systemPrompt: managedResources?.system_prompt,
	};
}

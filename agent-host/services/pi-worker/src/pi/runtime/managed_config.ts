import type { RuntimeMetadata } from "../schemas.ts";

export const DEFAULT_MANAGED_RUNTIME_BUILTIN_TOOLS = [
	"read",
	"bash",
	"edit",
	"write",
] as const;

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
	agentsMd?: string;
	customTools?: ManagedCustomToolPayload[];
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
		agentsMd: managedResources?.agents_md,
	};
}

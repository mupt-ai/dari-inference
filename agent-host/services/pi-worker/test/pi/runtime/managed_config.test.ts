import assert from "node:assert/strict";
import test from "node:test";

import {
	buildManagedRuntimeConfigPayload,
	DEFAULT_MANAGED_RUNTIME_BUILTIN_TOOLS,
} from "../../../src/pi/runtime/managed_config.ts";

test("buildManagedRuntimeConfigPayload extracts managed prompt, agents.md, and builtin tools", () => {
	assert.deepEqual(
		buildManagedRuntimeConfigPayload({
			agent_host: {
				execution_backend: "sandbox",
				managed_resources: {
					system_prompt: "You are the manifest-defined prompt.",
					agents_md: "# Project conventions\nKeep PRs small.\n",
					tool_profile: {
						builtin_tools: ["read", "bash"],
					},
				},
			},
		}),
		{
			executionBackend: "sandbox",
			toolProfile: {
				builtinTools: ["read", "bash"],
			},
			systemPrompt: "You are the manifest-defined prompt.",
			agentsMd: "# Project conventions\nKeep PRs small.\n",
		},
	);
});

test("buildManagedRuntimeConfigPayload defaults when managed resources are absent", () => {
	assert.deepEqual(buildManagedRuntimeConfigPayload(undefined), {
		executionBackend: "worker",
		toolProfile: {
			builtinTools: [...DEFAULT_MANAGED_RUNTIME_BUILTIN_TOOLS],
		},
		systemPrompt: undefined,
		agentsMd: undefined,
	});
});

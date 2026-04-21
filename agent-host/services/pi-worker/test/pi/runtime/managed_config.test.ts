import assert from "node:assert/strict";
import test from "node:test";

import {
	AGENT_HOST_BASE_SYSTEM_PROMPT,
	buildAgentHostSystemPrompt,
	buildManagedRuntimeConfigPayload,
	DEFAULT_MANAGED_RUNTIME_BUILTIN_TOOLS,
} from "../../../src/pi/runtime/managed_config.ts";

test("buildAgentHostSystemPrompt falls back to the base prompt", () => {
	assert.equal(buildAgentHostSystemPrompt(), AGENT_HOST_BASE_SYSTEM_PROMPT);
	assert.equal(
		buildAgentHostSystemPrompt("   \n"),
		AGENT_HOST_BASE_SYSTEM_PROMPT,
	);
});

test("buildAgentHostSystemPrompt appends the managed prompt after the base prompt", () => {
	assert.equal(
		buildAgentHostSystemPrompt("You are the manifest-defined prompt."),
		`${AGENT_HOST_BASE_SYSTEM_PROMPT}\n\nYou are the manifest-defined prompt.`,
	);
});

test("buildManagedRuntimeConfigPayload extracts managed prompt and builtin tools", () => {
	assert.deepEqual(
		buildManagedRuntimeConfigPayload({
			agent_host: {
				execution_backend: "sandbox",
				managed_resources: {
					system_prompt: "You are the manifest-defined prompt.",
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
	});
});

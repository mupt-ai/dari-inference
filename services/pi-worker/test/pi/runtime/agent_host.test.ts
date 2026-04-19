import assert from "node:assert/strict";
import test from "node:test";

import { buildBootstrapEnvironmentInput } from "../../../src/pi/runtime/agent_host.ts";
import type { InitializeRequest } from "../../../src/pi/schemas.ts";

function baseRequest(overrides: Partial<InitializeRequest> = {}): InitializeRequest {
	return {
		session_id: "sess_1",
		message_id: "msg_1",
		attempt: 1,
		message_parts: [{ type: "text", text: "hi" }],
		version_runtime_metadata_json: null,
		...overrides,
	} as InitializeRequest;
}

test("buildBootstrapEnvironmentInput defaults to openai gpt-5.4 and the builtin tool set", () => {
	const input = buildBootstrapEnvironmentInput(baseRequest());

	assert.equal((input.model as { provider: string }).provider, "openai");
	assert.equal((input.model as { id: string }).id, "gpt-5.4");
	assert.deepEqual(input.builtinTools, ["read", "bash", "edit", "write"]);
	assert.equal(input.systemPrompt.startsWith("You are an expert AI agent"), true);
	assert.deepEqual(input.skills, []);
	assert.deepEqual(input.customTools, []);
	assert.deepEqual(input.agentsFiles, []);
	assert.deepEqual(input.promptTemplates, []);
});

test("buildBootstrapEnvironmentInput honours the manifest-declared builtin tools and system prompt", () => {
	const input = buildBootstrapEnvironmentInput(
		baseRequest({
			version_runtime_metadata_json: {
				agent_host: {
					execution_backend: "sandbox",
					managed_resources: {
						system_prompt: "Manifest-declared prompt.",
						tool_profile: { builtin_tools: ["grep", "ls"] },
					},
				},
			},
		}),
	);

	assert.deepEqual(input.builtinTools, ["grep", "ls"]);
	assert.equal(input.systemPrompt.endsWith("Manifest-declared prompt."), true);
});

test("buildBootstrapEnvironmentInput maps managed custom tools to pi snapshot shape", () => {
	const input = buildBootstrapEnvironmentInput(
		baseRequest({
			managed_custom_tools: [
				{
					name: "weather",
					description: "Look up weather.",
					input_schema_json: {
						type: "object",
						properties: { city: { type: "string" } },
					},
				},
			],
		}),
	);

	assert.deepEqual(input.customTools, [
		{
			name: "weather",
			label: "weather",
			description: "Look up weather.",
			parameters: {
				type: "object",
				properties: { city: { type: "string" } },
			},
		},
	]);
});

test("buildBootstrapEnvironmentInput passes managed skills through verbatim", () => {
	const input = buildBootstrapEnvironmentInput(
		baseRequest({
			managed_skills: [
				{
					name: "review",
					description: "Review code changes.",
					location: ".dari/agent-resources/source-bundle/skills/review/SKILL.md",
					base_dir: ".dari/agent-resources/source-bundle/skills/review",
					content: "Use checklist.md before you summarize.",
					disable_model_invocation: true,
				},
			],
		}),
	);

	assert.deepEqual(input.skills, [
		{
			name: "review",
			description: "Review code changes.",
			location: ".dari/agent-resources/source-bundle/skills/review/SKILL.md",
			baseDir: ".dari/agent-resources/source-bundle/skills/review",
			content: "Use checklist.md before you summarize.",
			disableModelInvocation: true,
		},
	]);
});

test("buildBootstrapEnvironmentInput splits managed-resource files into agents files and prompt templates", () => {
	const input = buildBootstrapEnvironmentInput(
		baseRequest({
			version_runtime_metadata_json: {
				agent_host: {
					managed_resources: {
						files: [
							{ path: "AGENTS.md", content: "agents content" },
							{ path: "prompts/review.md", content: "review template" },
							{ path: "prompts/plan.txt", content: "plan template" },
							{ path: "other.md", content: "ignored" },
						],
					},
				},
			},
		}),
	);

	assert.deepEqual(input.agentsFiles, [
		{ path: "AGENTS.md", content: "agents content" },
	]);
	assert.deepEqual(input.promptTemplates, [
		{ name: "review", content: "review template" },
		{ name: "plan", content: "plan template" },
	]);
});

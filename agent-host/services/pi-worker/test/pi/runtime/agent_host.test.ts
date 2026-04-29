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

test("buildBootstrapEnvironmentInput defaults to OpenRouter GPT-5.1 and the builtin tool set", () => {
	const input = buildBootstrapEnvironmentInput(baseRequest());

	assert.equal((input.model as { provider: string }).provider, "openrouter");
	assert.equal((input.model as { id: string }).id, "openai/gpt-5.1");
	assert.deepEqual(input.builtinTools, ["read", "bash", "edit", "write"]);
	assert.equal(input.systemPrompt.startsWith("You are an expert AI agent"), true);
	assert.equal(input.appendSystemPrompt, undefined);
	assert.deepEqual(input.skills, []);
	assert.deepEqual(input.customTools, []);
	assert.deepEqual(input.agentsFiles, []);
});

test("buildBootstrapEnvironmentInput lists the manifest-declared builtin tools in the base prompt", () => {
	const input = buildBootstrapEnvironmentInput(
		baseRequest({
			version_runtime_metadata_json: {
				agent_host: {
					execution_backend: "sandbox",
					managed_resources: {
						tool_profile: { builtin_tools: ["grep", "ls"] },
					},
				},
			},
		}),
	);

	assert.deepEqual(input.builtinTools, ["grep", "ls"]);
	assert.match(input.systemPrompt, /Available tools:/);
	assert.match(input.systemPrompt, /- grep: /);
	assert.match(input.systemPrompt, /- ls: /);
	assert.doesNotMatch(input.systemPrompt, /- bash: /);
});

test("buildBootstrapEnvironmentInput appends the manifest system prompt via appendSystemPrompt", () => {
	const input = buildBootstrapEnvironmentInput(
		baseRequest({
			version_runtime_metadata_json: {
				agent_host: {
					managed_resources: {
						system_prompt: "Manifest-declared prompt.",
					},
				},
			},
		}),
	);

	assert.equal(input.systemPrompt.startsWith("You are an expert AI agent"), true);
	assert.doesNotMatch(input.systemPrompt, /Manifest-declared prompt\./);
	assert.deepEqual(input.appendSystemPrompt, ["Manifest-declared prompt."]);
});

test("buildBootstrapEnvironmentInput surfaces AGENTS.md from managed resources", () => {
	const input = buildBootstrapEnvironmentInput(
		baseRequest({
			version_runtime_metadata_json: {
				agent_host: {
					managed_resources: {
						agents_md: "# Conventions\nBe kind.\n",
					},
				},
			},
		}),
	);

	assert.deepEqual(input.agentsFiles, [
		{ path: "AGENTS.md", content: "# Conventions\nBe kind.\n" },
	]);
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

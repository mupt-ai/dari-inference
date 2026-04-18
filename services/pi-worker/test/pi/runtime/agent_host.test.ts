import { mkdtemp, mkdir, rm } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join } from "node:path";
import test from "node:test";
import assert from "node:assert/strict";

import {
	captureWorkflowEnvironmentSnapshot,
	SessionManager,
} from "@mupt-ai/pi-coding-agent";

import {
	createAgentHostSessionStepRuntime,
	createManagedTools,
} from "../../../src/pi/runtime/agent_host.ts";

test("createAgentHostSessionStepRuntime bootstraps a concrete OpenAI model", async () => {
	const tempRoot = await mkdtemp(join(tmpdir(), "dari-pi-kernel-worker-runtime-"));
	try {
		const agentDir = join(tempRoot, ".dari", "pi-agent-host");
		await mkdir(join(tempRoot, ".dari", "agent-resources"), { recursive: true });
		const runtime = await createAgentHostSessionStepRuntime({
			cwd: tempRoot,
			agentDir,
			sessionManager: SessionManager.inMemory(),
		});
		const environment = captureWorkflowEnvironmentSnapshot(runtime.session);

		assert.equal(environment.model.provider, "openai");
		assert.equal(environment.model.id, "gpt-5.4");
		assert.equal(environment.model.api, "openai-responses");
	} finally {
		await rm(tempRoot, { recursive: true, force: true });
	}
});

test("createManagedTools falls back to the default builtin set when unconfigured", () => {
	const tools = createManagedTools("/tmp/irrelevant");
	const names = tools.map((tool) => tool.name).sort();
	assert.deepEqual(names, ["bash", "edit", "read", "write"]);
});

test("createManagedTools honors the configured builtin tools", () => {
	const tools = createManagedTools("/tmp/irrelevant", ["grep", "ls", "find"]);
	const names = tools.map((tool) => tool.name).sort();
	assert.deepEqual(names, ["find", "grep", "ls"]);
});

test("createManagedTools dedupes requested builtin names", () => {
	const tools = createManagedTools("/tmp/irrelevant", ["grep", "grep", "ls"]);
	const names = tools.map((tool) => tool.name);
	assert.deepEqual(names, ["grep", "ls"]);
});

test("createManagedTools rejects unknown builtin names", () => {
	assert.throws(
		() => createManagedTools("/tmp/irrelevant", ["banana"]),
		/Unsupported managed builtin tool: banana/,
	);
});

test("createAgentHostSessionStepRuntime injects managed skills without runtime-config skill paths", async () => {
	const tempRoot = await mkdtemp(join(tmpdir(), "dari-pi-kernel-worker-runtime-"));
	try {
		const agentDir = join(tempRoot, ".dari", "pi-agent-host");
		await mkdir(join(tempRoot, ".dari", "agent-resources"), { recursive: true });
		const runtime = await createAgentHostSessionStepRuntime({
			cwd: tempRoot,
			agentDir,
			sessionManager: SessionManager.inMemory(),
			managedSkills: [
				{
					name: "review",
					description: "Review code changes.",
					location: ".dari/agent-resources/source-bundle/skills/review/SKILL.md",
					baseDir: ".dari/agent-resources/source-bundle/skills/review",
					content: "Use checklist.md before you summarize.",
				},
			],
		});
		const environment = captureWorkflowEnvironmentSnapshot(runtime.session);

		assert.deepEqual(environment.skills, [
			{
				name: "review",
				description: "Review code changes.",
				location: ".dari/agent-resources/source-bundle/skills/review/SKILL.md",
				baseDir: ".dari/agent-resources/source-bundle/skills/review",
				content: "Use checklist.md before you summarize.",
				sourceInfo: {
					path: ".dari/agent-resources/source-bundle/skills/review/SKILL.md",
					source: "agent-host:managed-skill",
					scope: "temporary",
					origin: "top-level",
					baseDir: ".dari/agent-resources/source-bundle/skills/review",
				},
				disableModelInvocation: false,
			},
		]);
	} finally {
		await rm(tempRoot, { recursive: true, force: true });
	}
});

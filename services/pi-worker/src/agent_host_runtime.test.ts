import { mkdtemp, mkdir, rm } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join } from "node:path";
import test from "node:test";
import assert from "node:assert/strict";

import {
	captureWorkflowEnvironmentSnapshot,
	SessionManager,
} from "@mupt-ai/pi-coding-agent";

import { createAgentHostSessionStepRuntime } from "./agent_host_runtime.ts";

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

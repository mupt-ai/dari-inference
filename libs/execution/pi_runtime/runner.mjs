import { mkdir } from "node:fs/promises";
import process from "node:process";

import {
	initializeSessionLoopState,
	stepSessionLoop,
} from "./packages/coding-agent/src/core/sdk.ts";
import { createAgentHostSessionStepRuntime } from "./agent_host_runtime.ts";

async function readRequest() {
	const chunks = [];
	for await (const chunk of process.stdin) {
		chunks.push(chunk);
	}
	const raw = Buffer.concat(chunks).toString("utf8").trim();
	if (!raw) {
		throw new Error("Missing JSON request payload on stdin.");
	}
	return JSON.parse(raw);
}

function writeResponse(payload) {
	process.stdout.write(JSON.stringify(payload));
}

function writeFailure(error) {
	const message = error instanceof Error ? error.message : String(error);
	writeResponse({
		ok: false,
		error: {
			message,
		},
	});
	process.exitCode = 1;
}

async function createRuntime(request) {
	if (typeof request.cwd !== "string" || request.cwd.length === 0) {
		throw new Error("Runner request cwd must be a non-empty string.");
	}
	if (typeof request.agentDir !== "string" || request.agentDir.length === 0) {
		throw new Error("Runner request agentDir must be a non-empty string.");
	}
	await mkdir(request.agentDir, { recursive: true });
	return createAgentHostSessionStepRuntime({
		cwd: request.cwd,
		agentDir: request.agentDir,
	});
}

function buildToolErrorResult(error) {
	const message = error instanceof Error ? error.message : String(error);
	return {
		content: [{ type: "text", text: message }],
		details: { error: message },
	};
}

async function initializeSessionLoop(request) {
	const runtime = await createRuntime(request);
	const state = await initializeSessionLoopState(request.prompt, runtime);
	return {
		ok: true,
		state,
		modelFallbackMessage: runtime.modelFallbackMessage ?? null,
	};
}

async function stepSession(request) {
	const runtime = await createRuntime(request);
	const result = await stepSessionLoop(request.state, request.stepCommand, runtime);
	return {
		ok: true,
		result,
		modelFallbackMessage: runtime.modelFallbackMessage ?? null,
	};
}

async function executeToolCall(request) {
	const runtime = await createRuntime(request);
	const toolRequest = request.toolRequest;
	if (
		toolRequest == null ||
		typeof toolRequest !== "object" ||
		typeof toolRequest.toolName !== "string" ||
		typeof toolRequest.toolCallId !== "string"
	) {
		throw new Error("Runner tool execution request is invalid.");
	}
	const tool = runtime.session.agent.state.tools.find(
		(candidate) => candidate.name === toolRequest.toolName,
	);
	if (!tool) {
		throw new Error(`Unknown Pi tool ${toolRequest.toolName}.`);
	}

	try {
		const result = await tool.execute(toolRequest.toolCallId, toolRequest.args);
		return {
			ok: true,
			result,
			isError: false,
		};
	} catch (error) {
		return {
			ok: true,
			result: buildToolErrorResult(error),
			isError: true,
		};
	}
}

async function main() {
	const request = await readRequest();
	switch (request.command) {
		case "initialize_session_loop":
			writeResponse(await initializeSessionLoop(request));
			return;
		case "step_session_loop":
			writeResponse(await stepSession(request));
			return;
		case "execute_tool_call":
			writeResponse(await executeToolCall(request));
			return;
		default:
			throw new Error(`Unsupported Pi runner command: ${String(request.command)}`);
	}
}

try {
	await main();
} catch (error) {
	writeFailure(error);
}

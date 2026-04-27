let cachedPiModule: Promise<any> | undefined;

export async function loadPiModule() {
	if (!cachedPiModule) {
		cachedPiModule = import("@mupt-ai/pi-coding-agent").then((module) => {
			if (hasLegacyKernelApi(module)) {
				return module;
			}
			assertFunction(module, "createAgentSession");
			assertFunction(module, "initializeSessionLoopState");
			assertFunction(module, "stepSessionLoop");
			if (!module.SessionManager || typeof module.SessionManager.inMemory !== "function") {
				throw new Error("Pi SDK SessionManager.inMemory() is not available.");
			}
			if (typeof module.SessionManager.fromSnapshot !== "function") {
				throw new Error("Pi SDK SessionManager.fromSnapshot() is not available.");
			}
			return buildSessionLoopAdapter(module);
		});
	}
	return cachedPiModule;
}

function hasLegacyKernelApi(module: Record<string, unknown>) {
	return (
		typeof module.captureWorkflowEnvironmentSnapshot === "function" &&
		typeof module.captureSessionLogSnapshot === "function" &&
		typeof module.initializeWorkflowState === "function" &&
		typeof module.stepWorkflowState === "function"
	);
}

function assertFunction(module: Record<string, unknown>, name: string) {
	if (typeof module[name] !== "function") {
		throw new Error(`Pi SDK export ${name} is not available.`);
	}
}

class PreparedProviderRequestError extends Error {
	constructor(
		readonly request: {
			model: Record<string, unknown>;
			context: Record<string, unknown>;
			options: Record<string, unknown>;
		},
	) {
		super("PI provider request prepared for host execution.");
	}
}

function buildSessionLoopAdapter(module: any) {
	async function createRuntime(environment: Record<string, any>, sessionLog: Record<string, any>) {
		const sessionManager = module.SessionManager.fromSnapshot(sessionLog);
		const customTools = buildHostExecutedCustomToolDefinitions(environment.customTools);
		const runtime = await module.createAgentSession({
			cwd: environment.cwd,
			agentDir: "/tmp/dari-pi-agent",
			sessionManager,
			model: environment.model,
			tools: [...(environment.builtinTools ?? []), ...customTools.map((tool) => tool.name)],
			customTools,
		});
		const promptParts = [environment.systemPrompt, ...(environment.appendSystemPrompt ?? [])]
			.filter((part) => typeof part === "string" && part.trim().length > 0);
		if (promptParts.length > 0) {
			runtime.session.agent.state.systemPrompt = promptParts.join("\n\n");
		}
		return runtime;
	}

	function buildHostExecutedCustomToolDefinitions(customTools: any[] | undefined) {
		return (customTools ?? []).map((tool) => ({
			name: tool.name,
			label: tool.label ?? tool.name,
			description: tool.description,
			parameters: tool.parameters ?? {},
			executionMode: "sequential",
			execute: async () => {
				throw new Error("Agent Host custom tools must be executed by the host activity.");
			},
		}));
	}

	function applySessionOps(runtime: any, ops: any[] | undefined) {
		for (const op of ops ?? []) {
			if (op?.type === "append_message") {
				runtime.session.sessionManager.appendMessage(op.message);
			} else if (op?.type === "append_custom_message") {
				runtime.session.sessionManager.appendCustomMessageEntry(
					op.customType,
					op.content,
					op.display,
					op.details,
				);
			} else if (op?.type === "append_compaction") {
				runtime.session.sessionManager.appendCompaction(
					op.summary,
					op.firstKeptEntryId,
					op.tokensBefore,
					op.details,
					op.fromExtension,
				);
			}
		}
	}

	function jsonSafe(value: unknown): unknown {
		return JSON.parse(JSON.stringify(value));
	}

	function buildReplayStream(events: Record<string, any>[]) {
		const message: Record<string, any> = {
			role: "assistant",
			content: [],
			stopReason: "stop",
			usage: { inputTokens: 0, outputTokens: 0, totalTokens: 0 },
		};
		let done = false;
		let finalEvent: Record<string, any> | undefined;
		const normalized = events.map((event) => normalizeAssistantEvent(event, message));
		return {
			async *[Symbol.asyncIterator]() {
				for (const event of normalized) {
					finalEvent = event;
					yield event;
				}
				done = true;
			},
			async result() {
				if (finalEvent?.type === "error") return finalEvent.error;
				if (finalEvent?.message) return finalEvent.message;
				if (!done) {
					for await (const _event of this) {
						void _event;
					}
				}
				if (finalEvent?.type === "error") return finalEvent.error;
				return finalEvent?.message ?? message;
			},
		};
	}

	function normalizeUsage(usage: Record<string, any> | undefined) {
		return {
			inputTokens: usage?.inputTokens ?? usage?.input_tokens ?? 0,
			outputTokens: usage?.outputTokens ?? usage?.output_tokens ?? 0,
			totalTokens: usage?.totalTokens ?? usage?.total_tokens ?? 0,
		};
	}

	function normalizeAssistantEvent(event: Record<string, any>, message: Record<string, any>) {
		if (event.type === "start") {
			return { type: "start", partial: structuredClone(message) };
		}
		if (event.type === "text_start") {
			message.content[event.contentIndex] = { type: "text", text: "" };
			return { type: "text_start", contentIndex: event.contentIndex, partial: structuredClone(message) };
		}
		if (event.type === "text_delta") {
			const block = message.content[event.contentIndex] ?? { type: "text", text: "" };
			block.text = `${block.text ?? ""}${event.delta ?? ""}`;
			message.content[event.contentIndex] = block;
			return { type: "text_delta", contentIndex: event.contentIndex, delta: event.delta ?? "", partial: structuredClone(message) };
		}
		if (event.type === "text_end") {
			const block = message.content[event.contentIndex] ?? { type: "text", text: "" };
			return { type: "text_end", contentIndex: event.contentIndex, content: block.text ?? "", partial: structuredClone(message) };
		}
		if (event.type === "thinking_start") {
			message.content[event.contentIndex] = { type: "thinking", thinking: "" };
			return { type: "thinking_start", contentIndex: event.contentIndex, partial: structuredClone(message) };
		}
		if (event.type === "thinking_delta") {
			const block = message.content[event.contentIndex] ?? { type: "thinking", thinking: "" };
			block.thinking = `${block.thinking ?? ""}${event.delta ?? ""}`;
			message.content[event.contentIndex] = block;
			return { type: "thinking_delta", contentIndex: event.contentIndex, delta: event.delta ?? "", partial: structuredClone(message) };
		}
		if (event.type === "thinking_end") {
			const block = message.content[event.contentIndex] ?? { type: "thinking", thinking: "" };
			return { type: "thinking_end", contentIndex: event.contentIndex, content: block.thinking ?? "", partial: structuredClone(message) };
		}
		if (event.type === "toolcall_start") {
			message.content[event.contentIndex] = { type: "toolCall", id: event.id, name: event.toolName, arguments: {}, partialJson: "" };
			return { type: "toolcall_start", contentIndex: event.contentIndex, partial: structuredClone(message) };
		}
		if (event.type === "toolcall_delta") {
			const block = message.content[event.contentIndex];
			if (block) block.partialJson = `${block.partialJson ?? ""}${event.delta ?? ""}`;
			return { type: "toolcall_delta", contentIndex: event.contentIndex, delta: event.delta ?? "", partial: structuredClone(message) };
		}
		if (event.type === "toolcall_end") {
			const block = message.content[event.contentIndex];
			if (block) {
				try {
					block.arguments = JSON.parse(block.partialJson || "{}");
				} catch {
					block.arguments = {};
				}
				delete block.partialJson;
			}
			return { type: "toolcall_end", contentIndex: event.contentIndex, toolCall: block, partial: structuredClone(message) };
		}
		if (event.type === "error") {
			message.stopReason = event.reason ?? "error";
			message.errorMessage = event.errorMessage ?? "Provider call failed.";
			message.usage = normalizeUsage(event.usage);
			return { type: "error", reason: message.stopReason, error: structuredClone(message) };
		}
		if (event.type === "done") {
			message.stopReason = event.reason ?? "stop";
			message.usage = normalizeUsage(event.usage);
			return { type: "done", reason: message.stopReason, message: structuredClone(message) };
		}
		return { ...event, partial: structuredClone(message) };
	}

	return {
		...module,
		buildWorkflowEnvironmentSnapshot(input: Record<string, unknown>) {
			return structuredClone(input);
		},
		emptySessionLogSnapshot(input: { cwd: string; sessionId: string }) {
			const manager = module.SessionManager.inMemory(input.cwd);
			manager.newSession({ id: input.sessionId });
			return manager.toSnapshot();
		},
		async initializeWorkflowState(prompt: unknown, environment: Record<string, any>, sessionLog: Record<string, any>) {
			const runtime = await createRuntime(environment, sessionLog);
			return module.initializeSessionLoopState(prompt, runtime, {
				expandPromptTemplates: false,
				source: "api",
			});
		},
		async stepWorkflowState(workflowState: Record<string, any>, sessionLog: Record<string, any>, command: Record<string, unknown>) {
			const runtime = await createRuntime(sessionLog.header ? { cwd: sessionLog.header.cwd } : {}, sessionLog);
			throw new Error("unreachable");
		},
		async stepSessionWorkflowState(
			workflowState: Record<string, any>,
			environment: Record<string, any>,
			sessionLog: Record<string, any>,
			command: Record<string, unknown>,
		) {
			const runtime = await createRuntime(environment, sessionLog);
			if (command.type === "complete_provider_response") {
				const replayEvents = Array.isArray((command as any).events) ? (command as any).events : [];
				runtime.session.agent.streamFn = () => buildReplayStream(replayEvents);
				command = { type: "run_assistant_turn" };
			} else if (command.type === "run_assistant_turn") {
				runtime.session.agent.streamFn = (model: unknown, context: unknown, options: Record<string, unknown> = {}) => {
					const { signal: _signal, onPayload: _onPayload, onResponse: _onResponse, ...serializableOptions } = options;
					throw new PreparedProviderRequestError({
						model: jsonSafe(model) as Record<string, unknown>,
						context: jsonSafe(context) as Record<string, unknown>,
						options: jsonSafe(serializableOptions) as Record<string, unknown>,
					});
				};
			}

			let result: any;
			try {
				result = await module.stepSessionLoop(workflowState, command, runtime);
			} catch (error) {
				if (error instanceof PreparedProviderRequestError) {
					return {
						state: workflowState,
						sessionLog,
						nextAction: "complete_provider_response",
						preparedProviderRequest: error.request,
						coreEvents: [],
						sessionEvents: [],
						sessionOps: [],
					};
				}
				throw error;
			}
			applySessionOps(runtime, result.sessionOps);
			return {
				...result,
				sessionLog: runtime.session.sessionManager.toSnapshot(),
			};
		},
	};
}

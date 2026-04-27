let cachedPiModule: Promise<any> | undefined;

export async function loadPiModule() {
	if (!cachedPiModule) {
		cachedPiModule = import("@mupt-ai/pi-coding-agent").then((module) => {
			assertFunction(module, "createAgentSession");
			assertFunction(module, "initializeSessionLoopState");
			assertFunction(module, "stepSessionLoop");
			if (!module.SessionManager || typeof module.SessionManager.inMemory !== "function") {
				throw new Error("Pi SDK SessionManager.inMemory() is not available.");
			}
			if (typeof module.SessionManager.fromSnapshot !== "function") {
				throw new Error("Pi SDK SessionManager.fromSnapshot() is not available.");
			}
			if (!module.AuthStorage || typeof module.AuthStorage.inMemory !== "function") {
				throw new Error("Pi SDK AuthStorage.inMemory() is not available.");
			}
			if (!module.ModelRegistry || typeof module.ModelRegistry.inMemory !== "function") {
				throw new Error("Pi SDK ModelRegistry.inMemory() is not available.");
			}
			if (!module.SettingsManager || typeof module.SettingsManager.inMemory !== "function") {
				throw new Error("Pi SDK SettingsManager.inMemory() is not available.");
			}
			assertFunction(module, "createExtensionRuntime");
			return buildSessionLoopAdapter(module);
		});
	}
	return cachedPiModule;
}

function assertFunction(module: Record<string, unknown>, name: string) {
	if (typeof module[name] !== "function") {
		throw new Error(`Pi SDK export ${name} is not available.`);
	}
}

function buildSessionLoopAdapter(module: any) {
	async function createRuntime(environment: Record<string, any>, sessionLog: Record<string, any>) {
		const sessionManager = module.SessionManager.fromSnapshot(sessionLog);
		const customTools = buildHostExecutedCustomToolDefinitions(environment.customTools);
		const authStorage = module.AuthStorage.inMemory();
		const runtime = await module.createAgentSession({
			cwd: environment.cwd,
			sessionManager,
			settingsManager: module.SettingsManager.inMemory(),
			authStorage,
			modelRegistry: module.ModelRegistry.inMemory(authStorage),
			resourceLoader: buildManagedResourceLoader(module, environment),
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

	function buildManagedResourceLoader(module: any, environment: Record<string, any>) {
		const skills = (environment.skills ?? []).map((skill: any) => ({
			name: skill.name,
			description: skill.description,
			filePath: skill.location,
			baseDir: skill.baseDir,
			disableModelInvocation: skill.disableModelInvocation ?? false,
			sourceInfo: { source: "agent-host", path: skill.location },
		}));
		return {
			getExtensions: () => ({ extensions: [], errors: [], runtime: module.createExtensionRuntime() }),
			getSkills: () => ({ skills, diagnostics: [] }),
			getPrompts: () => ({ prompts: [], diagnostics: [] }),
			getThemes: () => ({ themes: [], diagnostics: [] }),
			getAgentsFiles: () => ({ agentsFiles: environment.agentsFiles ?? [] }),
			getSystemPrompt: () => environment.systemPrompt,
			getAppendSystemPrompt: () => environment.appendSystemPrompt ?? [],
			extendResources: () => undefined,
			reload: async () => undefined,
		};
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

	async function prepareProviderRequest(workflowState: Record<string, any>, runtime: any) {
		const agent = runtime.session.agent;
		const coreState = workflowState.coreState;
		if (!coreState) {
			throw new Error("Cannot prepare a provider request without core loop state.");
		}
		if (coreState.phase !== "awaiting_assistant") {
			throw new Error(`Cannot prepare a provider request while core loop phase is ${coreState.phase}.`);
		}

		let messages = [
			...(Array.isArray(coreState.messages) ? coreState.messages : []),
			...(Array.isArray(coreState.pendingSteeringMessages) ? coreState.pendingSteeringMessages : []),
			...(Array.isArray(coreState.pendingFollowUpMessages) ? coreState.pendingFollowUpMessages : []),
		];
		if (agent.transformContext) {
			messages = await agent.transformContext(messages);
		}

		return {
			model: jsonSafe(agent.state.model) as Record<string, unknown>,
			context: jsonSafe({
				systemPrompt: coreState.systemPrompt,
				messages: await agent.convertToLlm(messages),
				tools: agent.state.tools,
			}) as Record<string, unknown>,
			options: jsonSafe({
				model: agent.state.model,
				reasoning: agent.state.thinkingLevel === "off" ? undefined : agent.state.thinkingLevel,
				sessionId: agent.sessionId,
				transport: agent.transport,
				thinkingBudgets: agent.thinkingBudgets,
				maxRetryDelayMs: agent.maxRetryDelayMs,
				toolExecution: agent.toolExecution,
			}) as Record<string, unknown>,
		};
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
		async stepSessionWorkflowState(
			workflowState: Record<string, any>,
			environment: Record<string, any>,
			sessionLog: Record<string, any>,
			command: Record<string, unknown>,
		) {
			const runtime = await createRuntime(environment, sessionLog);
			if (command.type === "resume_assistant_turn_with_events") {
				const replayEvents = Array.isArray((command as any).events) ? (command as any).events : [];
				runtime.session.agent.streamFn = () => buildReplayStream(replayEvents);
				command = { type: "run_assistant_turn" };
			} else if (command.type === "run_assistant_turn") {
				return {
					state: workflowState,
					sessionLog,
					nextAction: "run_provider_call",
					preparedProviderRequest: await prepareProviderRequest(workflowState, runtime),
					coreEvents: [],
					sessionEvents: [],
					sessionOps: [],
				};
			}

			const result = await module.stepSessionLoop(workflowState, command, runtime);
			applySessionOps(runtime, result.sessionOps);
			return {
				...result,
				sessionLog: runtime.session.sessionManager.toSnapshot(),
			};
		},
	};
}

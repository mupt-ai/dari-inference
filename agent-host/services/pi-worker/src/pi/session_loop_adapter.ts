import { prepareProviderRequest } from "./provider_request.ts";
import { buildReplayStream } from "./replay_stream.ts";
import { createSessionRuntime } from "./runtime/session_runtime.ts";
import { applySessionOps } from "./session_ops.ts";

export function buildSessionLoopAdapter(module: any) {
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
			const runtime = await createSessionRuntime(module, environment, sessionLog);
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
			const runtime = await createSessionRuntime(module, environment, sessionLog);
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

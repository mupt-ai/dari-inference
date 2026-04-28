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
			const result = await module.stepSessionLoop(workflowState, command, runtime);
			applySessionOps(runtime, result.sessionOps);
			return {
				...result,
				sessionLog: runtime.session.sessionManager.toSnapshot(),
			};
		},
	};
}

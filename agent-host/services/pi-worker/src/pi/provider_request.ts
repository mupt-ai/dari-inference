function jsonSafe(value: unknown): unknown {
	return JSON.parse(JSON.stringify(value));
}

export async function prepareProviderRequest(workflowState: Record<string, any>, runtime: any) {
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

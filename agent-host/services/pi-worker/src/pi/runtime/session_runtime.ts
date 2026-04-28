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

function buildSystemPrompt(environment: Record<string, any>) {
	const promptParts = [environment.systemPrompt, ...(environment.appendSystemPrompt ?? [])]
		.filter((part) => typeof part === "string" && part.trim().length > 0);
	const basePrompt = promptParts.length > 0 ? promptParts.join("\n\n") : undefined;
	const skillsPrompt = buildSkillsPrompt(environment.skills);
	if (!basePrompt) return skillsPrompt;
	return skillsPrompt ? `${basePrompt}${skillsPrompt}` : basePrompt;
}

function buildSkillsPrompt(skills: any[] | undefined) {
	const visibleSkills = (skills ?? []).filter((skill) => skill.disableModelInvocation !== true);
	if (visibleSkills.length === 0) return undefined;
	const lines = [
		"\n\nThe following skills provide specialized instructions for specific tasks.",
		"Use the read tool to load a skill's file when the task matches its description.",
		"When a skill file references a relative path, resolve it against the skill directory (parent of SKILL.md / dirname of the path) and use that absolute path in tool commands.",
		"",
		"<available_skills>",
	];
	for (const skill of visibleSkills) {
		lines.push("  <skill>");
		lines.push(`    <name>${escapeXml(String(skill.name ?? ""))}</name>`);
		lines.push(`    <description>${escapeXml(String(skill.description ?? ""))}</description>`);
		lines.push(`    <location>${escapeXml(String(skill.location ?? ""))}</location>`);
		lines.push("  </skill>");
	}
	lines.push("</available_skills>");
	return lines.join("\n");
}

function escapeXml(value: string) {
	return value
		.replace(/&/g, "&amp;")
		.replace(/</g, "&lt;")
		.replace(/>/g, "&gt;")
		.replace(/\"/g, "&quot;")
		.replace(/'/g, "&apos;");
}

export async function createSessionRuntime(
	module: any,
	environment: Record<string, any>,
	sessionLog: Record<string, any>,
) {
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
	runtime.session.agent.providerExecution = "external";
	const systemPrompt = buildSystemPrompt(environment);
	if (systemPrompt) {
		runtime.session.agent.state.systemPrompt = systemPrompt;
	}
	return runtime;
}

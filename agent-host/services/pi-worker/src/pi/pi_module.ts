let cachedPiModule: Promise<any> | undefined;

export async function loadPiModule() {
	if (!cachedPiModule) {
		cachedPiModule = import("@mupt-ai/pi-coding-agent").then((module) => {
			assertFunction(module, "captureWorkflowEnvironmentSnapshot");
			assertFunction(module, "captureSessionLogSnapshot");
			assertFunction(module, "initializeWorkflowState");
			assertFunction(module, "stepWorkflowState");
			if (!module.SessionManager || typeof module.SessionManager.inMemory !== "function") {
				throw new Error("Pi SDK SessionManager.inMemory() is not available.");
			}
			return module;
		});
	}
	return cachedPiModule;
}

function assertFunction(module: Record<string, unknown>, name: string) {
	if (typeof module[name] !== "function") {
		throw new Error(`Pi SDK export ${name} is not available.`);
	}
}

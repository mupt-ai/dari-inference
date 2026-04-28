import { buildSessionLoopAdapter } from "./session_loop_adapter.ts";

let cachedPiModule: Promise<any> | undefined;

export async function loadPiModule() {
	if (!cachedPiModule) {
		cachedPiModule = import("@mupt-ai/pi-coding-agent").then((module) => {
			assertPiSdk(module);
			return buildSessionLoopAdapter(module);
		});
	}
	return cachedPiModule;
}

function assertPiSdk(module: Record<string, any>) {
	assertFunction(module, "createAgentSession");
	assertFunction(module, "initializeSessionLoopState");
	assertFunction(module, "stepSessionLoop");
	assertFunction(module, "createExtensionRuntime");
	assertStaticFunction(module, "SessionManager", "inMemory");
	assertStaticFunction(module, "SessionManager", "fromSnapshot");
	assertStaticFunction(module, "AuthStorage", "inMemory");
	assertStaticFunction(module, "ModelRegistry", "inMemory");
	assertStaticFunction(module, "SettingsManager", "inMemory");
}

function assertFunction(module: Record<string, unknown>, name: string) {
	if (typeof module[name] !== "function") {
		throw new Error(`Pi SDK export ${name} is not available.`);
	}
}

function assertStaticFunction(module: Record<string, any>, exportName: string, functionName: string) {
	if (!module[exportName] || typeof module[exportName][functionName] !== "function") {
		throw new Error(`Pi SDK ${exportName}.${functionName}() is not available.`);
	}
}

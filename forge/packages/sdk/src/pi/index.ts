import type { Sandbox } from "@mupt-ai/forge";
import { SandboxRuntimeClient, SteppableRuntimeClient } from "@mupt-ai/forge/runtime-client";

export const DEFAULT_PI_RUNTIME_PACKAGE = "@mupt-ai/pi-coding-agent";

function defaultRuntimePackage(): string {
  return process.env.FORGE_RUNTIME_PACKAGE || DEFAULT_PI_RUNTIME_PACKAGE;
}

export class SandboxPiClient extends SandboxRuntimeClient {
  constructor(sandbox: Sandbox, runtimePackage = defaultRuntimePackage()) {
    super(sandbox, runtimePackage);
  }
}

export class SteppablePiClient extends SteppableRuntimeClient {
  constructor(runtimePackage = defaultRuntimePackage()) {
    super(runtimePackage);
  }
}

export type {
  RuntimeClient as PiClient,
  RuntimeSession as PiSession,
  RuntimeSessionOptions as PiSessionOptions,
} from "@mupt-ai/forge/runtime-client";

import type { Sandbox } from "@mupt-ai/forge";
import { SandboxRuntimeClient, SteppableRuntimeClient } from "@mupt-ai/forge/runtime-client";

export const DEFAULT_PI_RUNTIME_PACKAGE = "@mupt-ai/pi-coding-agent";

export class SandboxPiClient extends SandboxRuntimeClient {
  constructor(sandbox: Sandbox, runtimePackage = DEFAULT_PI_RUNTIME_PACKAGE) {
    super(sandbox, runtimePackage);
  }
}

export class SteppablePiClient extends SteppableRuntimeClient {
  constructor(runtimePackage = DEFAULT_PI_RUNTIME_PACKAGE) {
    super(runtimePackage);
  }
}

export type {
  RuntimeClient as PiClient,
  RuntimeSession as PiSession,
  RuntimeSessionOptions as PiSessionOptions,
} from "@mupt-ai/forge/runtime-client";

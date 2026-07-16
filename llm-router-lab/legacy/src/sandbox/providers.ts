import { DEFAULT_SANDBOX_PROVIDER } from "./defaults.js";

export const SANDBOX_PROVIDERS = ["modal"] as const;
export type SandboxProvider = (typeof SANDBOX_PROVIDERS)[number];

export function isSandboxProvider(value: string): value is SandboxProvider {
  return (SANDBOX_PROVIDERS as readonly string[]).includes(value);
}

export function parseSandboxProvider(value: string | undefined, optionName = "sandbox-provider"): SandboxProvider {
  const provider = value ?? DEFAULT_SANDBOX_PROVIDER;
  if (isSandboxProvider(provider)) return provider;
  throw new Error(`--${optionName} must be one of: ${SANDBOX_PROVIDERS.join(", ")}`);
}

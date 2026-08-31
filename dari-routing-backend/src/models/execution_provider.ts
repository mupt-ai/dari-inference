import { providerForModel } from "@mupt-ai/dari-router/policy-engine";
import type { ResolvedRouter } from "../types";

/** Actual serving provider for a canonical model on a resolved managed router. */
export function executionProviderForModel(
  credentials: ResolvedRouter,
  model: string,
): string {
  const configured = credentials.model_configs?.[model]?.provider?.trim();
  return configured || providerForModel(model);
}

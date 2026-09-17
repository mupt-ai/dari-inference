import type { ResolvedRouterModelConfig } from "../types";

export function effectiveContextWindow(config: ResolvedRouterModelConfig | undefined): number | null {
  const window = config?.context_window;
  const limit = config?.standard_context_limit;
  if (limit == null) return window ?? null;
  return Math.min(window ?? limit, limit);
}

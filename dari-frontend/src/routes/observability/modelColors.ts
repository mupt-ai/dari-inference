import { REASONING_EFFORTS, type ReasoningEffort } from "../../lib/reasoning";

const palette = [
  "var(--chart-1)",
  "var(--chart-2)",
  "var(--chart-3)",
  "var(--chart-4)",
  "var(--chart-5)",
  "var(--chart-6)",
  "var(--chart-7)",
  "var(--chart-8)",
  "var(--chart-9)",
  "color-mix(in srgb, var(--chart-1) 68%, hsl(var(--foreground)))",
  "color-mix(in srgb, var(--chart-2) 68%, hsl(var(--foreground)))",
  "color-mix(in srgb, var(--chart-3) 68%, hsl(var(--foreground)))",
  "color-mix(in srgb, var(--chart-4) 68%, hsl(var(--foreground)))",
  "color-mix(in srgb, var(--chart-5) 68%, hsl(var(--foreground)))",
  "color-mix(in srgb, var(--chart-6) 68%, hsl(var(--foreground)))",
  "color-mix(in srgb, var(--chart-7) 68%, hsl(var(--foreground)))",
  "color-mix(in srgb, var(--chart-8) 68%, hsl(var(--foreground)))",
  "color-mix(in srgb, var(--chart-9) 68%, hsl(var(--foreground)))",
];

export const OTHER_MODELS_COLOR = "hsl(var(--muted-foreground))";

export function modelColorMap(models: readonly string[]): Map<string, string> {
  const colors = new Map<string, string>();
  let colorIndex = 0;
  for (const model of models) {
    if (colors.has(model)) continue;
    if (model === "selector-unresolved") {
      colors.set(model, "var(--chart-red)");
      continue;
    }
    colors.set(model, palette[colorIndex % palette.length]);
    colorIndex += 1;
  }
  return colors;
}

/** A thinking level's color in every chart: the palette, from the highest level down. */
export function thinkingLevelColor(level: ReasoningEffort | null): string {
  if (level === null) return OTHER_MODELS_COLOR;
  return palette[REASONING_EFFORTS.length - 1 - REASONING_EFFORTS.indexOf(level)];
}

export function modelRouteKey(
  model: string,
  thinkingLevel: ReasoningEffort | null,
  provider: string | null,
): string {
  return JSON.stringify([provider, model, thinkingLevel]);
}

export function visibleModelColors(
  routes: Array<{
    model: string;
    thinking_level: ReasoningEffort | null;
    provider: string | null;
  }>,
): Map<string, string> {
  const colors = new Map<string, string>();
  let colorIndex = 0;
  for (const route of routes) {
    const key = modelRouteKey(route.model, route.thinking_level, route.provider);
    if (colors.has(key)) continue;
    if (route.model === "selector-unresolved") {
      colors.set(key, "var(--chart-red)");
      continue;
    }
    colors.set(key, palette[colorIndex % palette.length]);
    colorIndex += 1;
  }
  return colors;
}

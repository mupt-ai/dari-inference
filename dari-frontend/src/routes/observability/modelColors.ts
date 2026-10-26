import type { ReasoningEffort } from "@/lib/reasoning";

const palette = [
  "var(--chart-cyan)",
  "var(--chart-blue)",
  "var(--chart-amber)",
  "var(--chart-orange)",
  "var(--chart-green)",
  "var(--chart-violet)",
  "var(--chart-rose)",
  "var(--chart-lime)",
  "var(--chart-indigo)",
  "color-mix(in srgb, var(--chart-cyan) 68%, hsl(var(--foreground)))",
  "color-mix(in srgb, var(--chart-blue) 68%, hsl(var(--foreground)))",
  "color-mix(in srgb, var(--chart-amber) 68%, hsl(var(--foreground)))",
  "color-mix(in srgb, var(--chart-orange) 68%, hsl(var(--foreground)))",
  "color-mix(in srgb, var(--chart-green) 68%, hsl(var(--foreground)))",
  "color-mix(in srgb, var(--chart-violet) 68%, hsl(var(--foreground)))",
  "color-mix(in srgb, var(--chart-rose) 68%, hsl(var(--foreground)))",
  "color-mix(in srgb, var(--chart-lime) 68%, hsl(var(--foreground)))",
  "color-mix(in srgb, var(--chart-indigo) 68%, hsl(var(--foreground)))",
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

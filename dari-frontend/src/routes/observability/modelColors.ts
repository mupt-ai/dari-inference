const palette = [
  "var(--chart-cyan)",
  "var(--chart-blue)",
  "var(--chart-amber)",
  "var(--chart-orange)",
  "var(--chart-green)",
  "var(--chart-violet)",
];

export function modelColor(model: string): string {
  if (model === "selector-unresolved") return "var(--chart-red)";
  let hash = 0;
  for (let index = 0; index < model.length; index += 1) {
    hash = (hash * 31 + model.charCodeAt(index)) | 0;
  }
  return palette[Math.abs(hash) % palette.length];
}

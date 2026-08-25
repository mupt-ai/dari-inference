export function modelRouteDescription(
  modelPath: readonly string[],
  totalModelSteps: number,
): string {
  if (modelPath.length === 0) return "No downstream model was selected.";

  const modelCount = new Set(modelPath).size;
  return `${modelCount} ${modelCount === 1 ? "Model" : "Models"} Used · ${modelPath.length} ${modelPath.length === 1 ? "Route Segment" : "Route Segments"} · ${totalModelSteps} ${totalModelSteps === 1 ? "Model Step" : "Model Steps"}`;
}

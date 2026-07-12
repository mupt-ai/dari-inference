import type { HardCapability, InteractionItem, InteractionRequest, InteractionTool } from "./types";

export function requiredCapabilitiesFor(
  request: Pick<InteractionRequest, "items" | "tools" | "reasoning" | "responseFormat">
): HardCapability[] {
  const capabilities = new Set<HardCapability>();
  const reasoningEffort = request.reasoning?.effort;
  if ((reasoningEffort !== undefined && reasoningEffort !== "off") || request.items.some((item) => item.type === "reasoning")) {
    capabilities.add("reasoning");
  }
  if (request.items.some(itemHasImage)) capabilities.add("image_input");
  if (hasToolKind(request.items, request.tools, "function")) capabilities.add("function_tools");
  if (hasToolKind(request.items, request.tools, "custom")) capabilities.add("custom_tools");
  if (request.responseFormat !== undefined && request.responseFormat.type !== "text") capabilities.add("structured_output");
  return [...capabilities];
}

function hasToolKind(items: InteractionItem[], tools: InteractionTool[], kind: "function" | "custom"): boolean {
  return (
    tools.some((tool) => tool.kind === kind) ||
    items.some((item) => (item.type === "tool_call" || item.type === "tool_result") && item.kind === kind)
  );
}

function itemHasImage(item: InteractionItem): boolean {
  if (item.type === "message") return item.content.some((part) => part.type === "image");
  return item.type === "tool_result" && Array.isArray(item.output) && item.output.some((part) => part.type === "image");
}

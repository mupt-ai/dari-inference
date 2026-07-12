import type { HardCapability, InteractionItem, InteractionResponseFormat, InteractionTool, ReasoningEffort } from "./types";

export function requiredCapabilitiesFor(args: {
  items: InteractionItem[];
  tools: InteractionTool[];
  reasoningEffort?: ReasoningEffort;
  responseFormat?: InteractionResponseFormat;
}): HardCapability[] {
  const capabilities = new Set<HardCapability>();
  if ((args.reasoningEffort !== undefined && args.reasoningEffort !== "off") || args.items.some((item) => item.type === "reasoning")) {
    capabilities.add("reasoning");
  }
  if (args.items.some(itemHasImage)) capabilities.add("image_input");
  if (hasToolKind(args.items, args.tools, "function")) capabilities.add("function_tools");
  if (hasToolKind(args.items, args.tools, "custom")) capabilities.add("custom_tools");
  if (args.responseFormat !== undefined && args.responseFormat.type !== "text") capabilities.add("structured_output");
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

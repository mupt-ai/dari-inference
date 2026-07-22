import type { HardCapability } from "@dari/router-core";
import type { InteractionItem, InteractionRequest } from "./types";

export function requiredCapabilitiesFor(
  request: Pick<InteractionRequest, "items" | "responseFormat" | "toolChoice" | "tools">
): HardCapability[] {
  const capabilities = new Set<HardCapability>();
  if (request.items.some(itemHasImage)) capabilities.add("image_input");
  if (request.responseFormat !== undefined && request.responseFormat.type !== "text") capabilities.add("structured_output");
  if (
    request.tools.some((tool) => tool.kind === "hosted")
    || request.items.some((item) => item.type === "hosted_tool_call")
    || (typeof request.toolChoice === "object" && request.toolChoice.kind === "hosted")
  ) {
    capabilities.add("openai_hosted_web_search");
  }
  return [...capabilities];
}

function itemHasImage(item: InteractionItem): boolean {
  if (item.type === "message") return item.content.some((part) => part.type === "image");
  return item.type === "tool_result" && Array.isArray(item.output) && item.output.some((part) => part.type === "image");
}

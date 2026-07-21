import type { HardCapability } from "@dari/router-core";
import type { InteractionItem, InteractionRequest } from "./types";

export function requiredCapabilitiesFor(
  request: Pick<InteractionRequest, "items" | "responseFormat">
): HardCapability[] {
  const capabilities = new Set<HardCapability>();
  if (request.items.some(itemHasImage)) capabilities.add("image_input");
  if (request.responseFormat !== undefined && request.responseFormat.type !== "text") capabilities.add("structured_output");
  return [...capabilities];
}

function itemHasImage(item: InteractionItem): boolean {
  if (item.type === "message") return item.content.some((part) => part.type === "image");
  return item.type === "tool_result" && Array.isArray(item.output) && item.output.some((part) => part.type === "image");
}

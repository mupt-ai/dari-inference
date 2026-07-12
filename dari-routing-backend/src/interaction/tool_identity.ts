import { HttpError } from "../http/errors";
import type { InteractionTool } from "./types";

export function toolWireName(namespace: string | undefined, name: string): string {
  return namespace ? `${namespace}__${name}` : name;
}

export function toolsByWireName(tools: InteractionTool[]): Map<string, InteractionTool> {
  const indexed = new Map<string, InteractionTool>();
  for (const tool of tools) {
    const wireName = toolWireName(tool.namespace, tool.name);
    if (indexed.has(wireName)) {
      throw new HttpError(
        400,
        `Tool names must remain unique after namespace encoding; '${wireName}' is ambiguous.`,
        "invalid_request_error",
        "tools"
      );
    }
    indexed.set(wireName, tool);
  }
  return indexed;
}

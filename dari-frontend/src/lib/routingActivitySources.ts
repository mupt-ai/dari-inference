export const ROUTING_ACTIVITY_SOURCE_PROTOCOLS = [
  "openai_chat",
  "openai_responses",
  "anthropic_messages",
] as const;

export type RoutingActivitySourceProtocol =
  (typeof ROUTING_ACTIVITY_SOURCE_PROTOCOLS)[number];

const ROUTING_ACTIVITY_SOURCE_PROTOCOL_LABELS: Record<
  RoutingActivitySourceProtocol,
  string
> = {
  openai_chat: "Chat Completions",
  openai_responses: "OpenAI Responses",
  anthropic_messages: "Anthropic Messages",
};

export const CHAT_ACTIVITY_SOURCE_PROTOCOLS: RoutingActivitySourceProtocol[] = [
  "openai_chat",
];

const ROUTING_ACTIVITY_SOURCE_PROTOCOL_SET = new Set<string>(
  ROUTING_ACTIVITY_SOURCE_PROTOCOLS,
);

export function activitySourceProtocols(
  values: readonly string[],
): RoutingActivitySourceProtocol[] {
  const requestedValues = values.flatMap((value) =>
    value.split(",").map((part) => part.trim()),
  );
  if (requestedValues.includes("all")) {
    return [...ROUTING_ACTIVITY_SOURCE_PROTOCOLS];
  }
  const requested = new Set(
    requestedValues.filter((value) =>
      ROUTING_ACTIVITY_SOURCE_PROTOCOL_SET.has(value),
    ),
  );
  const protocols = ROUTING_ACTIVITY_SOURCE_PROTOCOLS.filter((protocol) =>
    requested.has(protocol),
  );
  return protocols.length ? protocols : [...ROUTING_ACTIVITY_SOURCE_PROTOCOLS];
}

export function activitySourceScopeParam(
  values: readonly RoutingActivitySourceProtocol[],
): string {
  const protocols = activitySourceProtocols(values);
  return protocols.length === ROUTING_ACTIVITY_SOURCE_PROTOCOLS.length
    ? "all"
    : protocols.join(",");
}

export function activitySourceProtocolLabel(
  value: RoutingActivitySourceProtocol,
): string {
  return ROUTING_ACTIVITY_SOURCE_PROTOCOL_LABELS[value];
}

import type { RoutingConversationDetail } from "../../lib/routingConversations";
import { activitySourceProtocolLabel } from "../../lib/routingActivitySources";
import { formatShortDate } from "./activityMetrics";

export function conversationHeaderContext(
  conversation: Pick<
    RoutingConversationDetail["conversation"],
    | "attributed_user_name"
    | "api_key_label"
    | "router_name"
    | "source_protocol"
    | "first_at"
  >,
): Array<{ label: string; value: string }> {
  return [
    {
      label: "Owner",
      value: conversation.attributed_user_name ?? "Shared / Unassigned",
    },
    {
      label: "API Key",
      value: conversation.api_key_label ?? "Deleted API Key",
    },
    { label: "Router", value: conversation.router_name ?? "Deleted Router" },
    {
      label: "Protocol",
      value: activitySourceProtocolLabel(conversation.source_protocol),
    },
    { label: "Started", value: formatShortDate(conversation.first_at) },
  ];
}

import { activityFetch } from "@/lib/api";
import type { RoutingActivityQueryFilters } from "@/lib/routingActivity";
import type { RoutingActivitySourceProtocol } from "@/lib/routingActivitySources";
import type { ReasoningEffort } from "@/lib/reasoning";
import type { RoutingSkillEvidenceSource } from "@/lib/routingToolSkills";
import type { RoutingToolExchange } from "@/lib/routingToolExchanges";
import { routingConversationParams } from "./routingConversationParams";
import type { RoutingConversationSort } from "./routingConversationParams";

export type {
  RoutingConversationSort,
  RoutingConversationSortColumn,
} from "./routingConversationParams";

/** A pull request this session opened or pushed to, newest first. */
export type ConversationPullRequest = {
  repository: string;
  number: number;
  url: string;
  title: string | null;
};

export type RoutingConversationSummary = {
  conversation_ref: string;
  conversation_id: string | null;
  agent_session_id: string | null;
  context_runs: number;
  source_protocol: RoutingActivitySourceProtocol;
  title: string | null;
  router_id: string | null;
  router_name: string | null;
  api_key_id: string | null;
  api_key_label: string | null;
  api_key_prefix: string | null;
  attributed_user_id: string | null;
  attributed_user_name: string | null;
  attributed_user_email: string | null;
  first_at: string;
  last_at: string;
  messages_sent: number;
  model_steps: number;
  model_switches: number;
  model_path: string[];
  provider_path: string[];
  provider_total_tokens: number;
  provider_spend_usd: string | null;
  priced_model_steps: number;
  unpriced_model_steps: number;
  has_error: boolean;
  has_aborted: boolean;
  terminal_status: "completed" | "provider_error" | "selector_error" | "aborted";
  retention: "retained" | "mixed" | "zdr";
  pull_requests: ConversationPullRequest[];
};

export type RoutingConversationsPage = {
  conversations: RoutingConversationSummary[];
  conversation_count: number;
  model_switches: number;
  conversations_with_model_switches: number;
  limit: number;
  offset: number;
  next_offset: number | null;
};

export type RoutingConversationSkillEvent = {
  event_type: "skill_use" | "skill_load";
  capability_id: string;
  observed_name: string;
  skill_version: string | null;
  evidence_source: RoutingSkillEvidenceSource;
};

export type AgentRequestClass = "main" | "subagent" | "workflow" | "auxiliary" | "compaction" | "side_reply" | "unknown";

export type RoutingRouteStep = {
  model: string;
  thinking_level: ReasoningEffort | null;
};

export type RoutingConversationStream = {
  request_class: AgentRequestClass;
  agent_id: string | null;
  parent_agent_id: string | null;
  agent_type: string | null;
  model_steps: number;
  model_path: string[];
  route_path: RoutingRouteStep[];
};

export type RoutingConversationStep = {
  id: string;
  conversation_id: string | null;
  source_protocol: RoutingActivitySourceProtocol;
  request_kind: string | null;
  request_class?: AgentRequestClass;
  agent_id?: string | null;
  parent_agent_id?: string | null;
  agent_type?: string | null;
  status: "completed" | "provider_error" | "selector_error" | "aborted";
  error_code: string | null;
  error_message: string | null;
  selected_model: string | null;
  selected_reasoning_effort: ReasoningEffort | null;
  selected_provider: string | null;
  // The name of the user's plan that served the step, when one did.
  subscription_account?: string | null;
  provider_input_tokens: number | null;
  provider_cache_read_tokens: number | null;
  provider_cache_write_tokens: number | null;
  provider_output_tokens: number | null;
  provider_total_tokens: number | null;
  provider_spend_usd: string | null;
  provider_pricing_known: boolean | null;
  selector_latency_ms: number | null;
  provider_latency_ms: number | null;
  total_latency_ms: number | null;
  message_count: number;
  has_declared_tools: boolean;
  received_at: string;
  completed_at: string | null;
  zdr: boolean;
  decision_source: string | null;
  selector_reason: string | null;
  selector_policy_bypassed: boolean;
  selector_selected_model: string | null;
  selector_selected_reasoning_effort: ReasoningEffort | null;
  selector_lease_turns: number | null;
  client_request_url: string | null;
  client_response_url: string | null;
  selector_output_url: string | null;
  client_request_format: RoutingClientRequestFormat | null;
  client_response_format: RoutingActivitySourceProtocol;
  skill_events: RoutingConversationSkillEvent[];
};

export type RoutingClientRequestFormat =
  | "chat_projection_v1"
  | "interaction_request_v1";

export type RoutingContextRunSummary = {
  context_run_ref: string;
  conversation_id: string | null;
  model_path: string[];
  route_path: RoutingRouteStep[];
  first_at: string;
  last_at: string;
  model_steps: number;
};

/** A commit the session made, as Dari's git hook reported it. */
export type ConversationCommit = {
  repository: string;
  sha: string;
  branch: string | null;
  url: string;
  reported_at: string;
};

export type RoutingConversationDetail = {
  conversation: RoutingConversationSummary;
  commits: ConversationCommit[];
  context_runs: RoutingContextRunSummary[];
  streams: RoutingConversationStream[];
  filtered_model_steps: number;
  focused_request_class?: AgentRequestClass | null;
  focused_agent_id?: string | null;
  steps: RoutingConversationStep[];
  tool_exchanges: RoutingToolExchange[];
  tool_exchanges_truncated: boolean;
  limit: number;
  offset: number;
  has_more: boolean;
  next_offset: number | null;
};

export type RoutingConversationListFilters = RoutingActivityQueryFilters & {
  sourceProtocols: RoutingActivitySourceProtocol[];
  search?: string;
  sort: RoutingConversationSort;
  limit?: number;
  offset?: number;
};

export function getRoutingConversations(
  organizationId: string,
  filters: RoutingConversationListFilters,
  signal?: AbortSignal
): Promise<RoutingConversationsPage> {
  const params = routingConversationParams(filters);
  return activityFetch<RoutingConversationsPage>(
    `/v1/organizations/${encodeURIComponent(organizationId)}/routing/activity/conversations?${params}`,
    { signal }
  );
}

export const CONVERSATION_DETAIL_DEFAULT_LIMIT = 25;
export const CONVERSATION_DETAIL_MAX_LIMIT = 100;
export const CONVERSATION_DETAIL_FETCH_LIMIT = CONVERSATION_DETAIL_MAX_LIMIT;
export const CONVERSATION_TIMELINE_DEFAULT_LIMIT = 25;

export function getRoutingConversation(
  organizationId: string,
  conversationRef: string,
  options?: { limit?: number; offset?: number; signal?: AbortSignal; requestClass?: AgentRequestClass; agentId?: string; focusStepId?: string },
): Promise<RoutingConversationDetail> {
  const limit = options?.limit ?? CONVERSATION_DETAIL_DEFAULT_LIMIT;
  const offset = options?.offset ?? 0;
  const params = new URLSearchParams({
    limit: String(limit),
    offset: String(offset),
  });
  if (options?.requestClass) params.set("request_class", options.requestClass);
  if (options?.agentId) params.set("agent_id", options.agentId);
  if (options?.focusStepId) params.set("focus_step_id", options.focusStepId);
  return activityFetch<RoutingConversationDetail>(
    `/v1/organizations/${encodeURIComponent(organizationId)}/routing/activity/conversations/${encodeURIComponent(conversationRef)}?${params}`,
    { signal: options?.signal },
  );
}

export function getRoutingConversationPayload(
  payloadUrl: string,
  signal?: AbortSignal
): Promise<unknown> {
  return activityFetch<unknown>(payloadUrl, { signal });
}

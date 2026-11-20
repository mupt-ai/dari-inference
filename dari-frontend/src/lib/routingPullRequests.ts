import { activityFetch } from "@/lib/api";
import type {
  ConversationPullRequest,
  RoutingConversationSummary,
} from "@/lib/routingConversations";

export type PullRequestSummary = {
  repository: string;
  number: number;
  url: string;
  title: string | null;
  branch: string | null;
  opened_at: string;
  conversation_count: number;
  model_steps: number;
  provider_total_tokens: number;
  provider_spend_usd: string | null;
  first_at: string;
  last_at: string;
  models: string[];
  people: { user_id: string | null; name: string | null }[];
};

export type PullRequestsPage = {
  pull_requests: PullRequestSummary[];
  limit: number;
  offset: number;
  next_offset: number | null;
};

export type PullRequestDetail = {
  pull_request: PullRequestSummary;
  conversations: RoutingConversationSummary[];
};

function pullRequestsPath(organizationId: string): string {
  return `/v1/organizations/${encodeURIComponent(organizationId)}/routing/activity/pull-requests`;
}

export function getPullRequests(
  organizationId: string,
  options: { limit: number; offset: number; search?: string; signal?: AbortSignal },
): Promise<PullRequestsPage> {
  const params = new URLSearchParams({
    limit: String(options.limit),
    offset: String(options.offset),
  });
  if (options.search) params.set("search", options.search);
  return activityFetch<PullRequestsPage>(`${pullRequestsPath(organizationId)}?${params}`, {
    signal: options.signal,
  });
}

export function getPullRequest(
  organizationId: string,
  repository: string,
  number: number,
  signal?: AbortSignal,
): Promise<PullRequestDetail> {
  return activityFetch<PullRequestDetail>(
    `${pullRequestsPath(organizationId)}/${repositorySegments(repository)}/${number}`,
    { signal },
  );
}

/** The compact label for a pull request, such as `dari-mono#1216`. */
export function pullRequestShortLabel(pullRequest: Pick<ConversationPullRequest, "repository" | "number">): string {
  const repo = pullRequest.repository.split("/").pop() ?? pullRequest.repository;
  return `${repo}#${pullRequest.number}`;
}

/** The app page for one pull request: /activity/pull-requests/{owner}/{repo}/{number}. */
export function pullRequestPagePath(repository: string, number: number): string {
  return `/activity/pull-requests/${repositorySegments(repository)}/${number}`;
}

function repositorySegments(repository: string): string {
  return repository.split("/").map(encodeURIComponent).join("/");
}

/** Distinct named people on a pull request, in the server's order. */
export function pullRequestPeopleLabel(people: PullRequestSummary["people"]): string {
  const names = people.map((person) => person.name).filter((name): name is string => Boolean(name));
  return names.length > 0 ? names.join(", ") : "Shared / Unassigned";
}

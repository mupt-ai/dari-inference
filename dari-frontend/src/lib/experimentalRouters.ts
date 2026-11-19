import { apiFetch } from "@/lib/api";
import type { CodingAgent, Router } from "@/lib/auth";

// A router an organization published for `dari <any agent> --template <name>`.
export type ExperimentalRouter = {
  flag: string;
  name: string;
  description: string | null;
  // After the user's subscriptions: their own key, then Dari credits.
  allow_byok: boolean;
  allow_managed: boolean;
  source_router_id: string;
  // Whether the current organization published it, and so may change it.
  yours: boolean;
  updated_at: string;
};

// Agents whose launch picks a router, with the `dari` subcommand that launches
// each. OpenClaw and Hermes route on their own setup.
export const TEMPLATE_AGENTS: readonly { value: CodingAgent; command: string }[] = [
  { value: "claude_code", command: "claude" },
  { value: "codex", command: "codex" },
  { value: "muse_code", command: "muse" },
  { value: "opencode", command: "opencode" },
  { value: "pi", command: "pi" },
];

// Any of those agents launches a template.
export function experimentCommand(flag: string): string {
  return `dari <agent> --template ${flag}`;
}

export async function listExperimentalRouters(
  organizationId: string,
): Promise<ExperimentalRouter[]> {
  const resp = await apiFetch<{ experimental_routers: ExperimentalRouter[] }>(
    `/v1/organizations/${organizationId}/experimental-routers`,
  );
  return resp.experimental_routers;
}

// Sets up the experiment's router in the organization, or brings the one set
// up earlier up to date.
// Without a choice, the copy runs on subscriptions first, then whatever the
// publisher allows.
export async function applyExperimentalRouter(
  organizationId: string,
  flag: string,
): Promise<Router> {
  return apiFetch<Router>(
    `/v1/organizations/${organizationId}/experimental-routers/${encodeURIComponent(flag)}/apply`,
    { method: "POST" },
  );
}

// Publishes one of the organization's routers for everyone. Everything but
// the router defaults to the router's own: its name, a flag made from the
// name, and its first coding agent.
export async function publishExperimentalRouter(
  organizationId: string,
  params: {
    source_router_id: string;
    flag?: string;
    name?: string;
    description?: string;
    allow_byok: boolean;
    allow_managed: boolean;
  },
): Promise<ExperimentalRouter> {
  return apiFetch<ExperimentalRouter>(
    `/v1/organizations/${organizationId}/experimental-routers`,
    { method: "POST", body: params },
  );
}

export async function unpublishExperimentalRouter(
  organizationId: string,
  flag: string,
): Promise<void> {
  await apiFetch<void>(
    `/v1/organizations/${organizationId}/experimental-routers/${encodeURIComponent(flag)}`,
    { method: "DELETE" },
  );
}

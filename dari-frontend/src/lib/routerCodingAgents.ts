import type { Router } from "@/lib/auth";

// Every coding agent `dari` launches. Everything else in the app that names
// coding agents reads this list.
//
// sharedDefault: the agent uses the default router until it is assigned
// elsewhere. The others get a router when `dari` sets them up, so until then
// they appear on no router.
// picksRouter: a launch picks its router, so a template can be used for it.
// OpenClaw, Hermes Agent, and Grok Build route on their own setup.
export const CODING_AGENTS = [
  { value: "claude_code", label: "Claude Code", sharedDefault: false, picksRouter: true },
  { value: "codex", label: "Codex", sharedDefault: false, picksRouter: true },
  { value: "muse_code", label: "Muse Code", sharedDefault: false, picksRouter: true },
  { value: "opencode", label: "OpenCode", sharedDefault: true, picksRouter: true },
  { value: "pi", label: "Pi", sharedDefault: true, picksRouter: true },
  { value: "openclaw", label: "OpenClaw", sharedDefault: true, picksRouter: false },
  { value: "hermes", label: "Hermes Agent", sharedDefault: true, picksRouter: false },
  { value: "antigravity", label: "Antigravity CLI", sharedDefault: true, picksRouter: true },
  { value: "grok_build", label: "Grok Build", sharedDefault: true, picksRouter: false },
] as const;

export type CodingAgent = (typeof CODING_AGENTS)[number]["value"];

// The coding agents a router serves: those assigned to it, plus, on the
// default router, the shared agents assigned nowhere.
export function routerCodingAgents(
  router: Router,
  routers: readonly Router[],
): (typeof CODING_AGENTS)[number][] {
  const assigned = new Set(routers.flatMap((candidate) => candidate.coding_agents));
  return CODING_AGENTS.filter(
    (agent) =>
      router.coding_agents.includes(agent.value) ||
      (router.is_default && agent.sharedDefault && !assigned.has(agent.value)),
  );
}

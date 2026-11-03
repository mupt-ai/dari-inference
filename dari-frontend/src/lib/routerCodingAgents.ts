import type { CodingAgent, Router } from "@/lib/auth";

export const CODING_AGENTS: readonly { value: CodingAgent; label: string }[] = [
  { value: "claude_code", label: "Claude Code" },
  { value: "codex", label: "Codex" },
  { value: "muse_code", label: "Muse Code" },
  { value: "opencode", label: "OpenCode" },
  { value: "pi", label: "Pi" },
  { value: "openclaw", label: "OpenClaw" },
  { value: "hermes", label: "Hermes Agent" },
];

// OpenCode, Pi, OpenClaw, and Hermes Agent share the default router until they
// are assigned elsewhere.
// The other agents get a router when `dari` sets them up, so until then they
// appear on no router.
const SHARED_DEFAULT_AGENTS: ReadonlySet<CodingAgent> = new Set([
  "opencode",
  "pi",
  "openclaw",
  "hermes",
]);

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
      (router.is_default &&
        SHARED_DEFAULT_AGENTS.has(agent.value) &&
        !assigned.has(agent.value)),
  );
}

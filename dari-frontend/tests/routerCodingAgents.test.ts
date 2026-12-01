import { expect, test } from "bun:test";

import type { Router } from "../src/lib/auth";
import { routerCodingAgents } from "../src/lib/routerCodingAgents";

function routerFixture(overrides: Partial<Router>): Router {
  return {
    id: "rtr_test",
    name: "Router",
    client_key: null,
    is_default: false,
    coding_agents: [],
    ...overrides,
  } as Router;
}

function agentLabels(router: Router, routers: Router[]): string[] {
  return routerCodingAgents(router, routers).map((agent) => agent.label);
}

test("the default router serves the shared agents until they are assigned elsewhere", () => {
  const defaultRouter = routerFixture({ id: "rtr_default", is_default: true });
  expect(agentLabels(defaultRouter, [defaultRouter])).toEqual([
    "OpenCode",
    "Pi",
    "OpenClaw",
    "Hermes Agent",
    "Antigravity CLI",
    "Grok Build",
  ]);

  const elsewhere = routerFixture({ id: "rtr_other", coding_agents: ["opencode", "grok_build"] });
  expect(agentLabels(defaultRouter, [defaultRouter, elsewhere])).toEqual([
    "Pi",
    "OpenClaw",
    "Hermes Agent",
    "Antigravity CLI",
  ]);
  expect(agentLabels(elsewhere, [defaultRouter, elsewhere])).toEqual(["OpenCode", "Grok Build"]);
});

test("Claude Code, Codex, and Muse Code appear only on the router they are set up on", () => {
  const defaultRouter = routerFixture({ id: "rtr_default", is_default: true });
  const claude = routerFixture({ id: "rtr_claude", coding_agents: ["claude_code"] });
  const routers = [defaultRouter, claude];

  expect(agentLabels(claude, routers)).toEqual(["Claude Code"]);
  expect(agentLabels(defaultRouter, routers)).toEqual([
    "OpenCode",
    "Pi",
    "OpenClaw",
    "Hermes Agent",
    "Antigravity CLI",
    "Grok Build",
  ]);
  expect(
    routerCodingAgents(
      routerFixture({ id: "rtr_unset" }),
      [defaultRouter, claude],
    ),
  ).toEqual([]);
});

test("an agent assigned to the default router shows there", () => {
  const defaultRouter = routerFixture({
    id: "rtr_default",
    is_default: true,
    coding_agents: ["codex"],
  });
  expect(agentLabels(defaultRouter, [defaultRouter])).toEqual([
    "Codex",
    "OpenCode",
    "Pi",
    "OpenClaw",
    "Hermes Agent",
    "Antigravity CLI",
    "Grok Build",
  ]);
});

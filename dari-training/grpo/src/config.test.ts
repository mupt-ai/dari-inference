import { describe, expect, it } from "vitest";

import { leaseTurnOptions, parseRunConfig } from "./config.js";

const minimal = {
  router: { frozenResolve: "resolves/set-a.json" },
  evals: { path: "evals/coding.json" },
  environments: [{ kind: "swebench", instances: ["django__django-11099"] }],
  policy: { endpoint: "http://127.0.0.1:8765/" },
};

describe("run config", () => {
  it("fills defaults and resolves paths against the config file", () => {
    expect(parseRunConfig(minimal, "/work/configs/run.json")).toEqual({
      agent: "pi",
      sandbox: "modal",
      maxTurns: 200,
      lease: { minTurns: 5, maxTurns: 200, decisionLag: 2 },
      router: { frozenResolve: "/work/configs/resolves/set-a.json" },
      evals: { path: "/work/configs/evals/coding.json", imputation: true, noise: 0.01 },
      environments: [{ kind: "swebench", instances: ["django__django-11099"] }],
      trajectories: 6,
      trajectoryConcurrency: 6,
      groupsPerUpdate: 4,
      concurrentGroups: 8,
      maxPolicyLag: 1,
      epochs: 1,
      seed: 42,
      budgetUsd: 200,
      policy: {
        endpoint: "http://127.0.0.1:8765",
        tokenEnv: "GRPO_POLICY_TOKEN",
        timeoutMs: 3_600_000,
      },
    });
  });

  it("accepts Harbor datasets, local task directories, and a live router", () => {
    const config = parseRunConfig(
      {
        ...minimal,
        router: { routerId: "rtr_1", organizationId: "org_1" },
        environments: [
          { kind: "harbor", dataset: "dari-ai/nextjs-selfbench", tasks: ["task-1"] },
          { kind: "harbor", dataset: "FineEnvs/MiMo-V2.6-RL-harbor-code", count: 50, startCommand: "start.sh" },
          { kind: "harbor", path: "envs/mine" },
        ],
      },
      "/work/run.json",
    );
    expect(config.router).toEqual({ routerId: "rtr_1", organizationId: "org_1" });
    expect(config.environments).toEqual([
      { kind: "harbor", dataset: "dari-ai/nextjs-selfbench", tasks: ["task-1"] },
      { kind: "harbor", dataset: "FineEnvs/MiMo-V2.6-RL-harbor-code", count: 50, startCommand: "start.sh" },
      { kind: "harbor", path: "/work/envs/mine" },
    ]);
  });

  it("offers every lease length in the configured range", () => {
    const config = parseRunConfig(
      { ...minimal, maxTurns: 40, lease: { minTurns: 5, maxTurns: 8 } },
      "/run.json",
    );
    expect(leaseTurnOptions(config.lease)).toEqual([5, 6, 7, 8]);
  });

  it("rejects configs that would train something else than intended", () => {
    const bad = (overrides: Record<string, unknown>) => () =>
      parseRunConfig({ ...minimal, ...overrides }, "/run.json");
    expect(bad({ agent: "codex" })).toThrow("config.agent must be one of pi");
    expect(bad({ sandbox: "docker" })).toThrow("config.sandbox must be one of modal, e2b");
    expect(bad({ sandbox: "e2b", environments: [{ kind: "harbor", path: "envs" }] })).toThrow(
      'Harbor environments need config.sandbox "modal"',
    );
    expect(bad({ lease: { minTurns: 4 } })).toThrow("at least 5");
    expect(bad({ maxTurns: 20, lease: { maxTurns: 30 } })).toThrow("lease.maxTurns");
    expect(bad({ lease: { decisionLag: 5 } })).toThrow("decisionLag");
    expect(bad({ environments: [] })).toThrow("non-empty array");
    expect(bad({ environments: [{ kind: "harbor", dataset: "d", tasks: ["a"], count: 1 }] })).toThrow(
      "tasks or count, not both",
    );
    expect(bad({ environments: [{ kind: "harbor", dataset: "d", path: "p" }] })).toThrow(
      "exactly one of dataset or path",
    );
    expect(bad({ environments: [{ kind: "mystery" }] })).toThrow('"swebench" or "harbor"');
    expect(bad({ environments: [{ kind: "swebench", instances: ["a", "a"] }] })).toThrow(
      "must not repeat",
    );
    expect(bad({ trajectories: 2, trajectoryConcurrency: 3 })).toThrow("trajectoryConcurrency");
    expect(bad({ budgetUsd: 0 })).toThrow("budgetUsd");
    expect(bad({ groupsPerUpdate: 4, concurrentGroups: 2 })).toThrow("concurrentGroups");
    expect(bad({ evals: { path: "e.json", noise: -1 } })).toThrow("config.evals.noise");
    expect(bad({ evals: { path: "e.json", imputation: "yes" } })).toThrow("config.evals.imputation");
    expect(bad({ policy: {} })).toThrow("config.policy.endpoint");
    expect(bad({ router: {} })).toThrow("config.router.routerId");
  });
});

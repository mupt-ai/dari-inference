// The one file that defines a GRPO run. Relative paths resolve against the
// config file's directory.
import { dirname, resolve } from "node:path";

import { LEASE_DECISION_TURN_LAG } from "@mupt-ai/dari-router/policy-engine";

export const CODING_AGENTS = ["pi"] as const;
export type CodingAgent = (typeof CODING_AGENTS)[number];

// Every routing decision commits its model to a lease; shorter leases would let
// the policy pay cold starts every few turns.
export const MIN_LEASE_TURNS = 5;

export type EnvironmentConfig =
  | { kind: "swebench"; instances: string[] }
  // Harbor tasks from a Hugging Face dataset or a local directory: the named
  // `tasks`, `count` of them drawn with the run seed, or all of them.
  | ({ kind: "harbor" } & ({ dataset: string } | { path: string }) & HarborTaskChoice);

export interface HarborTaskChoice {
  tasks?: string[] | undefined;
  count?: number | undefined;
  // Run in every sandbox restored from a snapshot. Snapshots keep files, not
  // processes, so tasks whose setup starts services (MCP backends) restart
  // them here.
  startCommand?: string | undefined;
}

export type RouterConfig =
  | { frozenResolve: string }
  | { routerId: string; organizationId: string };

export interface LeaseConfig {
  minTurns: number;
  maxTurns: number;
  // Turns before a lease ends at which the next decision's observation is
  // captured; defaults to production's prefetch lag.
  decisionLag: number;
}

export interface EvalsConfig {
  path: string;
  // Impute missing scores the way production does, calibrated against the
  // router resolution's public eval catalog.
  imputation: boolean;
  // Per-group score noise as a fraction of each eval's scale range; 0 is off.
  noise: number;
}

export const SANDBOX_PROVIDERS = ["modal", "e2b"] as const;
export type SandboxProvider = (typeof SANDBOX_PROVIDERS)[number];

export interface RunConfig {
  agent: CodingAgent;
  // Where agent sandboxes run. Harbor environments build Modal images, so they
  // need "modal".
  sandbox: SandboxProvider;
  maxTurns: number;
  lease: LeaseConfig;
  router: RouterConfig;
  evals: EvalsConfig;
  environments: EnvironmentConfig[];
  trajectories: number;
  trajectoryConcurrency: number;
  // Finished task groups combined into one policy update.
  groupsPerUpdate: number;
  // Task groups rolling out at once. Above groupsPerUpdate, rollouts keep
  // running while an update trains, so some decisions come from an older
  // policy version.
  concurrentGroups: number;
  // Decisions sampled more than this many versions behind the policy being
  // updated are dropped from the update.
  maxPolicyLag: number;
  epochs: number;
  seed: number;
  budgetUsd: number;
  policy: { endpoint: string; tokenEnv: string; timeoutMs: number };
}

const DEFAULT_MAX_TURNS = 200;
const DEFAULT_EVAL_NOISE = 0.01;
const DEFAULT_POLICY_TIMEOUT_MS = 60 * 60 * 1_000;

export function parseRunConfig(value: unknown, configPath: string): RunConfig {
  const config = record(value, "config");
  const base = dirname(resolve(configPath));
  const path = (raw: unknown, label: string) => resolve(base, string(raw, label));

  const agent = config["agent"] ?? "pi";
  if (!CODING_AGENTS.includes(agent as CodingAgent)) {
    throw new Error(`config.agent must be one of ${CODING_AGENTS.join(", ")}`);
  }
  const sandbox = config["sandbox"] ?? "modal";
  if (!SANDBOX_PROVIDERS.includes(sandbox as SandboxProvider)) {
    throw new Error(`config.sandbox must be one of ${SANDBOX_PROVIDERS.join(", ")}`);
  }
  const maxTurns = positiveInteger(config["maxTurns"] ?? DEFAULT_MAX_TURNS, "config.maxTurns");

  const leaseRaw = record(config["lease"] ?? {}, "config.lease");
  const lease = {
    minTurns: positiveInteger(leaseRaw["minTurns"] ?? MIN_LEASE_TURNS, "config.lease.minTurns"),
    // Any length from minTurns up to the whole trajectory by default.
    maxTurns: positiveInteger(leaseRaw["maxTurns"] ?? maxTurns, "config.lease.maxTurns"),
    decisionLag: nonNegativeInteger(
      leaseRaw["decisionLag"] ?? LEASE_DECISION_TURN_LAG,
      "config.lease.decisionLag",
    ),
  };
  if (lease.minTurns < MIN_LEASE_TURNS) {
    throw new Error(`config.lease.minTurns must be at least ${MIN_LEASE_TURNS}`);
  }
  if (lease.maxTurns < lease.minTurns || lease.maxTurns > maxTurns) {
    throw new Error("config.lease.maxTurns must be between lease.minTurns and maxTurns");
  }
  if (lease.decisionLag >= lease.minTurns) {
    throw new Error("config.lease.decisionLag must be shorter than lease.minTurns");
  }

  const routerRaw = record(config["router"], "config.router");
  const router: RouterConfig = routerRaw["frozenResolve"] !== undefined
    ? { frozenResolve: path(routerRaw["frozenResolve"], "config.router.frozenResolve") }
    : {
        routerId: string(routerRaw["routerId"], "config.router.routerId"),
        organizationId: string(routerRaw["organizationId"], "config.router.organizationId"),
      };

  const environmentsRaw = config["environments"];
  if (!Array.isArray(environmentsRaw) || environmentsRaw.length === 0) {
    throw new Error("config.environments must be a non-empty array");
  }
  const environments = environmentsRaw.map((entry, index) =>
    environment(entry, `config.environments[${index}]`, path),
  );

  const trajectories = positiveInteger(config["trajectories"] ?? 6, "config.trajectories");
  const trajectoryConcurrency = positiveInteger(
    config["trajectoryConcurrency"] ?? trajectories,
    "config.trajectoryConcurrency",
  );
  if (trajectoryConcurrency > trajectories) {
    throw new Error("config.trajectoryConcurrency cannot exceed config.trajectories");
  }
  const budgetUsd = config["budgetUsd"] ?? 200;
  if (typeof budgetUsd !== "number" || !Number.isFinite(budgetUsd) || budgetUsd <= 0) {
    throw new Error("config.budgetUsd must be a positive number");
  }

  const evalsRaw = record(config["evals"], "config.evals");
  const imputation = evalsRaw["imputation"] ?? true;
  if (typeof imputation !== "boolean") throw new Error("config.evals.imputation must be a boolean");
  const noise = evalsRaw["noise"] ?? DEFAULT_EVAL_NOISE;
  if (typeof noise !== "number" || !Number.isFinite(noise) || noise < 0 || noise > 0.5) {
    throw new Error("config.evals.noise must be a number from 0 to 0.5");
  }

  const groupsPerUpdate = positiveInteger(
    config["groupsPerUpdate"] ?? 4,
    "config.groupsPerUpdate",
  );
  const maxPolicyLag = nonNegativeInteger(config["maxPolicyLag"] ?? 1, "config.maxPolicyLag");
  // Beyond (maxPolicyLag + 1) × groupsPerUpdate, extra slots only sit idle:
  // the scheduler never starts a group whose update would exceed the lag.
  const concurrentGroups = positiveInteger(
    config["concurrentGroups"] ?? (maxPolicyLag + 1) * groupsPerUpdate,
    "config.concurrentGroups",
  );
  if (concurrentGroups < groupsPerUpdate) {
    throw new Error("config.concurrentGroups must be at least config.groupsPerUpdate");
  }

  const policyRaw = record(config["policy"], "config.policy");
  if (sandbox === "e2b" && environments.some((environment) => environment.kind === "harbor")) {
    throw new Error('Harbor environments need config.sandbox "modal"; they build Modal images');
  }
  return {
    agent: agent as CodingAgent,
    sandbox: sandbox as SandboxProvider,
    maxTurns,
    lease,
    router,
    evals: { path: path(evalsRaw["path"], "config.evals.path"), imputation, noise },
    environments,
    trajectories,
    trajectoryConcurrency,
    groupsPerUpdate,
    concurrentGroups,
    maxPolicyLag,
    epochs: positiveInteger(config["epochs"] ?? 1, "config.epochs"),
    seed: positiveInteger(config["seed"] ?? 42, "config.seed"),
    budgetUsd,
    policy: {
      endpoint: string(policyRaw["endpoint"], "config.policy.endpoint").replace(/\/$/, ""),
      tokenEnv: string(policyRaw["tokenEnv"] ?? "GRPO_POLICY_TOKEN", "config.policy.tokenEnv"),
      timeoutMs: positiveInteger(
        policyRaw["timeoutMs"] ?? DEFAULT_POLICY_TIMEOUT_MS,
        "config.policy.timeoutMs",
      ),
    },
  };
}

// Every lease length the policy may pick, in order.
export function leaseTurnOptions(lease: LeaseConfig): number[] {
  return Array.from(
    { length: lease.maxTurns - lease.minTurns + 1 },
    (_, index) => lease.minTurns + index,
  );
}

function environment(
  value: unknown,
  label: string,
  path: (raw: unknown, label: string) => string,
): EnvironmentConfig {
  const entry = record(value, label);
  if (entry["kind"] === "swebench") {
    return { kind: "swebench", instances: stringList(entry["instances"], `${label}.instances`) };
  }
  if (entry["kind"] === "harbor") {
    if (entry["tasks"] !== undefined && entry["count"] !== undefined) {
      throw new Error(`${label} takes tasks or count, not both`);
    }
    const choice: HarborTaskChoice = {
      ...(entry["tasks"] === undefined ? {} : { tasks: stringList(entry["tasks"], `${label}.tasks`) }),
      ...(entry["count"] === undefined ? {} : { count: positiveInteger(entry["count"], `${label}.count`) }),
      ...(entry["startCommand"] === undefined
        ? {}
        : { startCommand: string(entry["startCommand"], `${label}.startCommand`) }),
    };
    if ((entry["path"] === undefined) === (entry["dataset"] === undefined)) {
      throw new Error(`${label} takes exactly one of dataset or path`);
    }
    return entry["path"] !== undefined
      ? { kind: "harbor", path: path(entry["path"], `${label}.path`), ...choice }
      : { kind: "harbor", dataset: string(entry["dataset"], `${label}.dataset`), ...choice };
  }
  throw new Error(`${label}.kind must be "swebench" or "harbor"`);
}

function record(value: unknown, label: string): Record<string, unknown> {
  if (typeof value !== "object" || value === null || Array.isArray(value)) {
    throw new Error(`${label} must be an object`);
  }
  return value as Record<string, unknown>;
}

function string(value: unknown, label: string): string {
  if (typeof value !== "string" || value.length === 0) {
    throw new Error(`${label} must be a non-empty string`);
  }
  return value;
}

function stringList(value: unknown, label: string): string[] {
  if (
    !Array.isArray(value) ||
    value.length === 0 ||
    value.some((entry) => typeof entry !== "string" || entry.length === 0)
  ) {
    throw new Error(`${label} must be a non-empty array of strings`);
  }
  if (new Set(value).size !== value.length) throw new Error(`${label} must not repeat`);
  return value as string[];
}

function positiveInteger(value: unknown, label: string): number {
  if (typeof value !== "number" || !Number.isSafeInteger(value) || value <= 0) {
    throw new Error(`${label} must be a positive integer`);
  }
  return value;
}

function nonNegativeInteger(value: unknown, label: string): number {
  if (typeof value !== "number" || !Number.isSafeInteger(value) || value < 0) {
    throw new Error(`${label} must be a non-negative integer`);
  }
  return value;
}

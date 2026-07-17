#!/usr/bin/env node

import {
  assertKnownFlags,
  numberFlag,
  parseCli,
  requiredStringFlag,
  stringFlag,
  type Flags,
} from "./args.js";
import { isMainModule } from "./main-module.js";
import { writeGrpoEvalArtifacts } from "../grpo/evalArtifacts.js";
import {
  createEvalCatalogSnapshot,
  createEvalPermutation,
} from "../grpo/evalPermutation.js";
import {
  loadProductionRoutingExperiment,
  type ProductionRouterIdentity,
} from "../routing/productionRouting.js";
import { nowIso } from "../utils/time.js";

const FLAGS = [
  "router-id",
  "organization-id",
  "api-key-env",
  "out-dir",
  "groups",
  "seed",
] as const;

type Options = {
  routerId: string;
  outDir: string;
  groups: number;
  seed: number;
} & ProductionRouterIdentity;

export async function main(argv: string[]): Promise<void> {
  const { flags } = parseCli(["snapshot-grpo-evals", ...argv]);
  assertKnownFlags(flags, FLAGS, "snapshot-grpo-evals");
  const options = resolveOptions(flags);
  const identity: ProductionRouterIdentity =
    options.organizationId === undefined
      ? { apiKey: options.apiKey }
      : { organizationId: options.organizationId };
  const experiment = await loadProductionRoutingExperiment({
    routerId: options.routerId,
    ...identity,
  });
  const snapshot = createEvalCatalogSnapshot({
    routerId: options.routerId,
    capturedAt: nowIso(),
    catalog: experiment.publicEvalCatalog,
  });
  const groups = Array.from({ length: options.groups }, (_, groupIndex) => {
    const seed = options.seed + groupIndex;
    return {
      schemaVersion: 1,
      kind: "grpo_eval_group",
      groupIndex,
      seed,
      permutation: createEvalPermutation({ snapshot, seed }),
    };
  });

  const { snapshotPath, groupsPath } = await writeGrpoEvalArtifacts({
    outDir: options.outDir,
    snapshot,
    groups,
  });

  console.log(
    JSON.stringify({
      snapshotPath,
      groupsPath,
      groupCount: groups.length,
    }),
  );
}

function resolveOptions(flags: Flags): Options {
  const groups = numberFlag(flags, "groups") ?? 1;
  const seed = numberFlag(flags, "seed") ?? 42;
  if (!Number.isSafeInteger(groups) || groups <= 0) {
    throw new Error("--groups must be a positive safe integer");
  }
  if (!Number.isSafeInteger(seed) || seed + groups - 1 > Number.MAX_SAFE_INTEGER) {
    throw new Error("--seed and generated group seeds must be safe integers");
  }

  const organizationId = stringFlag(flags, "organization-id");
  const apiKeyEnv = stringFlag(flags, "api-key-env") ?? "DARI_ROUTER_API_KEY";
  const apiKey = organizationId ? undefined : process.env[apiKeyEnv];

  const common = {
    routerId: requiredStringFlag(flags, "router-id"),
    outDir: requiredStringFlag(flags, "out-dir"),
    groups,
    seed,
  };
  if (organizationId) return { ...common, organizationId };
  if (!apiKey) {
    throw new Error(
      `Missing --organization-id and ${apiKeyEnv} is not set; provide one router identity`,
    );
  }
  return { ...common, apiKey };
}

if (isMainModule(import.meta.url)) {
  main(process.argv.slice(2)).catch((error) => {
    console.error(error instanceof Error ? error.message : String(error));
    process.exitCode = 1;
  });
}

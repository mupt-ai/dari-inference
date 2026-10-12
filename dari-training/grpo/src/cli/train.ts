#!/usr/bin/env node

// bun run train -- --config grpo/configs/example.json --out-dir runs/my-run
//
// Everything that defines the run lives in the config file. Re-running the
// same command resumes; --evaluation runs a fixed policy without updating it.
import { createHash } from "node:crypto";
import { mkdir, readFile } from "node:fs/promises";
import { basename, dirname, join, resolve } from "node:path";

import { ensureHarborTaskResources } from "../adapters/harbor/harbor_tasks.js";
import { parseRunConfig, type RunConfig } from "../config.js";
import type { GrpoGroupResult } from "../orchestration/groupTypes.js";
import { GrpoPolicyClient } from "../orchestration/policyClient.js";
import {
  loadProductionRoutingExperiment,
  type ProductionRoutingExperiment,
} from "../routing/productionRouting.js";
import { createRunSummary, runGroups, writeRunSummary } from "../run/runLoop.js";
import {
  assertPolicyContinuity,
  loadOrCreateRunState,
  type RunOptions,
  type UpdateRecord,
  type RunState,
} from "../run/runState.js";
import { appendJsonl } from "../storage/json.js";
import { defaultRunId } from "../utils/ids.js";
import type { JsonObject } from "../types.js";
import { formatErrorForLog, ProgressLogger } from "../utils/progressLogger.js";
import { nowIso } from "../utils/time.js";
import {
  assertKnownFlags,
  booleanFlag,
  parseCli,
  requiredStringFlag,
  stringValueFlag,
} from "./args.js";
import { isMainModule } from "./main-module.js";

const TRAIN_FLAGS = [
  "config",
  "out-dir",
  "evaluation",
  "continue-checkpoint",
  "no-progress",
  "verbose",
] as const;

export async function main(argv: string[]): Promise<void> {
  const { flags } = parseCli(["train", ...argv]);
  assertKnownFlags(flags, TRAIN_FLAGS, "train");
  const configPath = requiredStringFlag(flags, "config");
  const config = parseRunConfig(JSON.parse(await readFile(configPath, "utf8")), configPath);
  const outDir = resolve(
    stringValueFlag(flags, "out-dir") ??
      join("runs", defaultRunId(basename(configPath).replace(/\.json$/, ""))),
  );
  // Read once: the manifest pins exactly the bytes the experiment loads.
  const frozenResolveBytes = "frozenResolve" in config.router
    ? await readFile(config.router.frozenResolve)
    : null;
  const options: RunOptions = {
    config,
    configDir: dirname(resolve(configPath)),
    frozenResolveSha256: frozenResolveBytes === null
      ? null
      : createHash("sha256").update(frozenResolveBytes).digest("hex"),
    outDir,
    runId: basename(outDir),
    mode: booleanFlag(flags, "evaluation") ? "evaluation" : "train",
    continueCheckpoint: booleanFlag(flags, "continue-checkpoint"),
  };
  if (options.mode === "train" && config.trajectories < 2) {
    throw new Error("Training needs at least two trajectories per group");
  }
  const verbose = booleanFlag(flags, "verbose");
  const logger = new ProgressLogger({
    title: `GRPO ${options.mode}`,
    stream: process.stderr,
    enabled: !booleanFlag(flags, "no-progress"),
    verbose,
  });
  const statusPath = join(outDir, "status.jsonl");
  const groups: GrpoGroupResult[] = [];
  const updates: UpdateRecord[] = [];
  let state: RunState | undefined;

  try {
    await mkdir(outDir, { recursive: true });
    const tokenEnv = config.policy.tokenEnv;
    const bearerToken = process.env[tokenEnv];
    const policyClient = new GrpoPolicyClient(config.policy.endpoint, {
      timeoutMs: config.policy.timeoutMs,
      ...(bearerToken === undefined || bearerToken.length === 0 ? {} : { bearerToken }),
    });
    const experiment = await loadExperiment(config, frozenResolveBytes);
    state = await loadOrCreateRunState(options, policyClient);
    await assertPolicyContinuity(options, state, policyClient);
    await ensureHarborTaskResources({
      rows: state.groups.map((group) => group.row),
      outDir,
      sandbox: config.sandbox,
      logger,
    });
    const summary = await runGroups({
      options,
      state,
      experiment,
      policyClient,
      logger,
      groups,
      updates,
    });
    await writeRunSummary(outDir, summary);
    await appendJsonl(statusPath, { event: `run_${summary.status}`, createdAt: nowIso() });
    process.stdout.write(`${JSON.stringify({ ...summary, groups: undefined }, null, 2)}\n`);
  } catch (error) {
    const message = formatErrorForLog(error, { verbose });
    const policyVersion =
      updates.at(-1)?.nextPolicyVersion ?? state?.policyAtLaunch.policyVersion ?? 0;
    await writeRunSummary(
      outDir,
      createRunSummary(options, state, groups, updates, policyVersion, "failed", message),
    ).catch(() => undefined);
    await appendJsonl(statusPath, { event: "run_failed", error: message, createdAt: nowIso() })
      .catch(() => undefined);
    logger.error(message);
    process.exitCode = 1;
  } finally {
    logger.close();
  }
}

async function loadExperiment(
  config: RunConfig,
  frozenResolveBytes: Buffer | null,
): Promise<ProductionRoutingExperiment> {
  if (frozenResolveBytes !== null) {
    // A frozen resolve carries the organization and every routing input, so
    // the ids only namespace prefix-hit hashes and just need to be stable.
    return await loadProductionRoutingExperiment({
      routerId: "frozen-resolve-router",
      organizationId: "frozen-resolve",
      frozenResolve: JSON.parse(frozenResolveBytes.toString("utf8")) as JsonObject,
      evalScoreImputation: config.evals.imputation,
    });
  }
  if (!("routerId" in config.router)) throw new Error("config.router needs a routerId");
  return await loadProductionRoutingExperiment({
    routerId: config.router.routerId,
    organizationId: config.router.organizationId,
    evalScoreImputation: config.evals.imputation,
  });
}

if (isMainModule(import.meta.url)) {
  main(process.argv.slice(2)).catch((error) => {
    process.stderr.write(`${error instanceof Error ? error.stack ?? error.message : String(error)}\n`);
    process.exit(1);
  });
}

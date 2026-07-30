#!/usr/bin/env node

import { mkdir } from "node:fs/promises";
import { join } from "node:path";

import type { GrpoGroupResult } from "../../orchestration/groupTypes.js";
import { GrpoPolicyClient } from "../../orchestration/policyClient.js";
import { loadProductionRoutingExperiment } from "../../routing/productionRouting.js";
import { appendJsonl } from "../../storage/json.js";
import { nowIso } from "../../utils/time.js";
import { formatErrorForLog, ProgressLogger } from "../../utils/progressLogger.js";
import { assertKnownFlags, booleanFlag, parseCli } from "../args.js";
import { isMainModule } from "../main-module.js";
import { GRPO_RUN_FLAGS, resolveOptions } from "./run-options.js";
import {
  createRunSummary,
  runTaskGroups,
  writeRunSummary,
} from "./run-task-groups.js";
import { assertPolicyContinuity, loadOrCreateRunState } from "./run-state.js";

export async function main(argv: string[]): Promise<void> {
  const { flags } = parseCli(["run-swebench-grpo", ...argv]);
  assertKnownFlags(flags, GRPO_RUN_FLAGS, "run:swebench-grpo");
  const options = resolveOptions(flags);
  const logger = new ProgressLogger({
    title: "SWE-bench GRPO",
    stream: process.stderr,
    enabled: !booleanFlag(flags, "no-progress"),
    verbose: options.verbose,
  });
  const statusPath = join(options.outDir, "status.jsonl");
  const groups: GrpoGroupResult[] = [];

  try {
    await mkdir(options.outDir, { recursive: true });
    const policyClient = new GrpoPolicyClient(options.policyEndpoint, {
      timeoutMs: options.policyTimeoutMs,
      ...(options.policyBearerToken === undefined
        ? {}
        : { bearerToken: options.policyBearerToken }),
    });
    const experiment = await loadProductionRoutingExperiment({
      routerId: options.routerId,
      organizationId: options.organizationId,
      ...(options.frozenResolvePath === undefined
        ? {}
        : {
            frozenResolvePath: options.frozenResolvePath,
            ...(options.frozenResolveSha256 === undefined
              ? {}
              : { frozenResolveSha256: options.frozenResolveSha256 }),
          }),
    });
    const state = await loadOrCreateRunState(options, flags, experiment, policyClient);
    await assertPolicyContinuity(options, state.rows, state.policyAtLaunch, policyClient);

    const summary = await runTaskGroups({
      options,
      state,
      experiment,
      policyClient,
      logger,
      groups,
    });
    await writeRunSummary(options.outDir, summary);
    if (summary.status === "completed") {
      await appendJsonl(statusPath, {
        event: "run_completed",
        ...summary,
        createdAt: nowIso(),
      });
    }
    process.stdout.write(`${JSON.stringify(summary, null, 2)}\n`);
  } catch (error) {
    const message = formatErrorForLog(error, { verbose: options.verbose });
    const summary = createRunSummary(options, options.taskCount, groups, "failed", message);
    await writeRunSummary(options.outDir, summary).catch(() => undefined);
    await appendJsonl(statusPath, {
      event: "run_failed",
      error: message,
      createdAt: nowIso(),
    }).catch(() => undefined);
    logger.error(message);
    process.exitCode = 1;
  } finally {
    logger.close();
  }
}

if (isMainModule(import.meta.url)) {
  main(process.argv.slice(2)).catch((error) => {
    process.stderr.write(`${error instanceof Error ? error.stack ?? error.message : String(error)}\n`);
    process.exit(1);
  });
}

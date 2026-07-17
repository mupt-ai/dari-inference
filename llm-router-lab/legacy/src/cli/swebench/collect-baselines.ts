#!/usr/bin/env node
import { mkdir, readFile } from "node:fs/promises";
import { basename, join, resolve } from "node:path";
import { isMainModule } from "../main-module.js";
import {
  assertKnownFlags,
  booleanFlag,
  numberFlag,
  parseCli,
  requiredStringFlag,
  stringValueFlag,
  type Flags,
} from "../args.js";
import { DEFAULT_MODAL_APP } from "../../modal/defaults.js";
import {
  DEFAULT_SANDBOX_OPERATION_TIMEOUT_MS,
  DEFAULT_SANDBOX_SESSION_TIMEOUT_MS,
  DEFAULT_UPLOAD_EXCLUDES,
} from "../../sandbox/defaults.js";
import {
  DEFAULT_CONFIG,
  DEFAULT_DATASET,
  DEFAULT_SPLIT,
  DEFAULT_SWEBENCH_MAX_TURNS,
  DEFAULT_SWEBENCH_MODEL_TIMEOUT_MS,
  DEFAULT_SWEBENCH_SNAPSHOT_TTL_MS,
  DEFAULT_SWEBENCH_TEST_TIMEOUT_MS,
  DEFAULT_SWEBENCH_TOOL_TIMEOUT_MS,
} from "../../adapters/swebench/defaults.js";
import { resolveUploadExcludes } from "../../sandbox/uploadExcludes.js";
import type { ModalSandboxConfig } from "../../modal/types.js";
import { parseModelSpec } from "../../models/modelRegistry.js";
import { writeJson } from "../../storage/jsonl.js";
import { defaultRunId } from "../../utils/ids.js";
import { formatErrorForLog, ProgressLogger } from "../../utils/progressLogger.js";
import {
  optionalRowString,
  parseTaskRows,
  requiredRowString,
  type SwebenchTaskRow,
} from "../../adapters/swebench/swebench_rows.js";
import { OFFICIAL_SWEBENCH_INSTANCE_WORKDIR } from "../../adapters/swebench/swebench_setup.js";
import {
  rowSelectionForFlags,
  sandboxProviderForFlags,
  setupPlan,
  setupProgressConfig,
  swebenchSnapshotCachePath,
  taskConcurrencyForFlags,
} from "./flags.js";
import { batchSetupMetadata } from "./setup.js";
import { loadRows } from "./rows.js";
import { swebenchBaselineTask } from "./task-runner.js";
import { runBaselineBatch } from "../collect/baseline-batch.js";

const OFFICIAL_SWEBENCH_PER_TASK_IMAGE = "official-swebench-image-per-task";
const SWEBENCH_UPLOAD_EXCLUDES = [".git", "*/.git"];
export const SWEBENCH_BASELINE_BATCH_KIND = "swebench_baselines_batch";
const COLLECT_SWEBENCH_BASELINES_FLAGS = [
  "best-model",
  "run-id",
  "instance-id",
  "instances-file",
  "row-file-template",
  "offset",
  "limit",
  "out-dir",
  "sandbox-provider",
  "max-turns",
  "setup-only",
  "rerun-completed",
  "keep-debug-artifacts",
  "no-progress",
  "verbose",
  "task-concurrency",
] as const;

async function main(): Promise<void> {
  const parsed = parseCli(["collect-swebench-baselines", ...process.argv.slice(2)]);
  assertKnownFlags(parsed.flags, COLLECT_SWEBENCH_BASELINES_FLAGS, "collect:swebench-baselines");
  const explicitRunId = stringValueFlag(parsed.flags, "run-id");
  const defaultBatchRunId = explicitRunId ?? defaultRunId("swebench");
  const outDir = resolve(stringValueFlag(parsed.flags, "out-dir") ?? join("runs", defaultBatchRunId));
  const runId = explicitRunId ?? basename(outDir);
  const verbose = booleanFlag(parsed.flags, "verbose");
  const logger = new ProgressLogger({
    title: "SWE-bench baseline collection",
    stream: process.stderr,
    enabled: !booleanFlag(parsed.flags, "no-progress"),
    verbose,
  });

  try {
    await mkdir(outDir, { recursive: true });
    const dataset = DEFAULT_DATASET;
    const config = DEFAULT_CONFIG;
    const split = DEFAULT_SPLIT;
    const selection = await rowSelectionForFlags(parsed.flags);
    const sandboxProvider = sandboxProviderForFlags(parsed.flags);
    const modal: ModalSandboxConfig = {
      appName: DEFAULT_MODAL_APP,
      baseImage: OFFICIAL_SWEBENCH_PER_TASK_IMAGE,
      timeoutMs: DEFAULT_SANDBOX_SESSION_TIMEOUT_MS,
      workdir: OFFICIAL_SWEBENCH_INSTANCE_WORKDIR,
      snapshotTtlMs: DEFAULT_SWEBENCH_SNAPSHOT_TTL_MS,
    };
    const bestModel = parseModelSpec(requiredStringFlag(parsed.flags, "best-model"));
    const setupOnly = booleanFlag(parsed.flags, "setup-only");
    const snapshotCachePath = swebenchSnapshotCachePath(outDir);
    const uploadExcludes = resolveUploadExcludes([...DEFAULT_UPLOAD_EXCLUDES, ...SWEBENCH_UPLOAD_EXCLUDES]);

    logger.update({ phase: "fetching tasks", lastEvent: "loading SWE-bench rows", completed: 0, failed: 0, skipped: 0 });
    logger.phase("fetching tasks", "fetching SWE-bench task selection", {
      dataset,
      config,
      split,
      offset: selection.offset,
      limit: selection.limit,
    });
    const rows = await selectedRows(parsed.flags, selection, { dataset, config, split });
    if (rows.length === 0) throw new Error("No SWE-bench rows selected");
    logger.update({ taskTotal: rows.length });

    await writeJson(
      join(outDir, "instances.json"),
      rows.map((row, index) => ({
        index,
        instanceId: requiredRowString(row, "instance_id"),
        repo: optionalRowString(row, "repo"),
        version: optionalRowString(row, "version"),
      })),
    );

    const tasks = rows.map((row, index) =>
      swebenchBaselineTask({
        row,
        index,
        outDir,
        sandboxProvider,
        modal,
        uploadExcludes,
        snapshotCacheEnabled: true,
        snapshotCachePath,
        setupOnly,
      }),
    );

    const outcome = await runBaselineBatch({
      outDir,
      runId,
      tasks,
      bestModel,
      maxTurns: numberFlag(parsed.flags, "max-turns") ?? DEFAULT_SWEBENCH_MAX_TURNS,
      sandboxProvider,
      modal,
      modelTimeoutMs: DEFAULT_SWEBENCH_MODEL_TIMEOUT_MS,
      toolTimeoutMs: DEFAULT_SWEBENCH_TOOL_TIMEOUT_MS,
      testTimeoutMs: DEFAULT_SWEBENCH_TEST_TIMEOUT_MS,
      sandboxOperationTimeoutMs: DEFAULT_SANDBOX_OPERATION_TIMEOUT_MS,
      setupProgress: setupProgressConfig(),
      taskConcurrency: taskConcurrencyForFlags(parsed.flags),
      uploadExcludes,
      skipExisting: !booleanFlag(parsed.flags, "rerun-completed"),
      setupOnly,
      keepDebugArtifacts: booleanFlag(parsed.flags, "keep-debug-artifacts"),
      logger,
      verbose,
      batchKind: SWEBENCH_BASELINE_BATCH_KIND,
      adapterMetadata: {
        adapter: "swebench",
        dataset,
        config,
        split,
        offset: selection.offset,
        limit: selection.limit,
        instanceIds: selection.instanceIds,
        setup: batchSetupMetadata(setupPlan()),
        snapshotCache: {
          enabled: true,
          cachePath: snapshotCachePath,
        },
      },
    });
    process.stdout.write(`${JSON.stringify({ kind: "swebench_baselines_batch_result", ...outcome.finalFields }, null, 2)}\n`);
    if (outcome.failed > 0) process.exitCode = 1;
  } catch (error) {
    logger.error(formatErrorForLog(error, { verbose }));
    process.exitCode = 1;
  } finally {
    logger.close();
  }
}

async function selectedRows(
  flags: Flags,
  selection: Awaited<ReturnType<typeof rowSelectionForFlags>>,
  dataset: { dataset: string; config: string; split: string },
): Promise<SwebenchTaskRow[]> {
  const rowFileTemplate = stringValueFlag(flags, "row-file-template");
  if (rowFileTemplate === undefined) return await loadRows({ ...selection, ...dataset });
  if (!rowFileTemplate.includes("{instance_id}")) {
    throw new Error("--row-file-template must include {instance_id}");
  }

  const selectedIds = selection.instanceIds.slice(selection.offset, selection.offset + selection.limit);
  if (selectedIds.length === 0) {
    throw new Error("--row-file-template requires --instance-id or --instances-file");
  }

  return await Promise.all(
    selectedIds.map(async (instanceId) => {
      const path = resolve(rowFileTemplate.replaceAll("{instance_id}", instanceId));
      const rows = parseTaskRows(await readFile(path, "utf8"));
      const row = rows.find((candidate) => requiredRowString(candidate, "instance_id") === instanceId);
      if (row === undefined) throw new Error(`Instance ${instanceId} was not found in ${path}`);
      return row;
    }),
  );
}

if (isMainModule(import.meta.url)) {
  main().catch((error) => {
    process.stderr.write(`${formatErrorForLog(error, { verbose: process.argv.includes("--verbose") })}\n`);
    process.exit(1);
  });
}

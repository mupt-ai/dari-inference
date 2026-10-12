import { cp, readdir, rm } from "node:fs/promises";
import { join, relative, sep } from "node:path";

import { agentInstructions } from "../../agent/defaults.js";
import type { SwebenchTaskRow } from "../swebench/swebench_rows.js";
import type { ModalSandboxConfig } from "../../modal/types.js";
import { DEFAULT_MODAL_APP } from "../../modal/defaults.js";
import { DEFAULT_SWEBENCH_SNAPSHOT_TTL_MS } from "../swebench/defaults.js";
import { DEFAULT_SANDBOX_SESSION_TIMEOUT_MS } from "../../sandbox/defaults.js";
import type { ProgressLogger } from "../../utils/progressLogger.js";
import { mapWithConcurrency } from "../../utils/concurrency.js";
import { createRng } from "../../utils/random.js";
import { DEFAULT_HARBOR_IMAGE_BUILD_CONCURRENCY } from "./defaults.js";
import {
  downloadHarborTask,
  listHarborTaskDirs,
  resolveHarborDatasetRevision,
} from "./harbor_hub.js";
import { ensureHarborImage, type HarborSandboxImage } from "./harbor_image.js";
import {
  harborRow,
  localHarborRow,
  requiredHarborRow,
  type HarborTaskRow,
} from "./harbor_rows.js";
import { readHarborTaskSpec, type HarborTaskSpec } from "./harbor_spec.js";
import { harborVerifier } from "./harbor_verify.js";
import {
  buildRootSnapshotCache,
  rootSnapshotCachePath,
} from "../../sandbox/rootSnapshotCacheKey.js";
import type { PreparedTask } from "../../run/environments.js";
import type { SandboxProvider } from "../../config.js";
import { mcpServerPorts } from "../../sandbox/mcpTools.js";

// Which tasks of a Harbor source to run: the named ones, `count` drawn with
// the run seed, or all of them.
export interface HarborTaskSelection {
  tasks?: string[] | undefined;
  count?: number | undefined;
  seed: number;
  startCommand?: string | undefined;
}

/**
 * Pins the selected tasks at the dataset's current revision, so resumes and
 * reruns download the exact bytes the run was created against.
 */
export async function harborDatasetRows(
  dataset: string,
  selection: HarborTaskSelection,
): Promise<HarborTaskRow[]> {
  const revision = await resolveHarborDatasetRevision(dataset);
  const taskDirs = await listHarborTaskDirs(dataset, revision);
  const byId = new Map(taskDirs.map((taskDir) => [taskDir.split("/").at(-1)!, taskDir]));
  if (byId.size !== taskDirs.length) {
    throw new Error(`Harbor dataset ${dataset}@${revision} has two task directories with the same name`);
  }
  return selectHarborTasks([...byId.keys()], selection, `Harbor dataset ${dataset}@${revision}`)
    .map((task) => withStartCommand(harborRow(dataset, revision, byId.get(task)!), selection));
}

/**
 * The selected task directories under a local Harbor path, copied into the
 * run so later edits to the directory cannot change a run that already
 * started and the run resumes without it. A task's solution/ never enters the
 * run.
 */
export async function localHarborRows(
  path: string,
  selection: HarborTaskSelection,
  outDir: string,
): Promise<HarborTaskRow[]> {
  const directories = (await readdir(path, { withFileTypes: true }))
    .filter((entry) => entry.isDirectory() && !entry.name.startsWith("."))
    .map((entry) => entry.name)
    .sort();
  const selected = selectHarborTasks(directories, selection, path);
  const { rootDir } = harborResourceDirs(outDir);
  for (const task of selected) {
    // Runs only while the run is created, so every task is copied fresh:
    // leftovers from a failed earlier attempt are never pinned.
    const source = join(path, task);
    const destination = join(rootDir, task, "source");
    await rm(destination, { recursive: true, force: true });
    await cp(source, destination, {
      recursive: true,
      filter: (file) => relative(source, file).split(sep)[0] !== "solution",
    });
  }
  return selected.map((task) => withStartCommand(localHarborRow(task), selection));
}

function withStartCommand(row: HarborTaskRow, selection: HarborTaskSelection): HarborTaskRow {
  return selection.startCommand === undefined ? row : { ...row, _harbor_start_command: selection.startCommand };
}

export function selectHarborTasks(
  available: string[],
  selection: HarborTaskSelection,
  label: string,
): string[] {
  if (available.length === 0) throw new Error(`${label} contains no Harbor task directories`);
  if (selection.tasks !== undefined) {
    const missing = selection.tasks.filter((task) => !available.includes(task));
    if (missing.length > 0) throw new Error(`${label} has no tasks ${missing.join(", ")}`);
    return selection.tasks;
  }
  if (selection.count === undefined) return available;
  if (selection.count > available.length) {
    throw new Error(`${label} has ${available.length} tasks, fewer than count ${selection.count}`);
  }
  const shuffled = [...available].sort();
  const rng = createRng(selection.seed);
  for (let index = shuffled.length - 1; index > 0; index -= 1) {
    const swap = Math.floor(rng() * (index + 1));
    [shuffled[index], shuffled[swap]] = [shuffled[swap]!, shuffled[index]!];
  }
  return shuffled.slice(0, selection.count);
}

export function harborResourceDirs(outDir: string): { rootDir: string; imageCachePath: string } {
  const rootDir = join(outDir, "harbor");
  return { rootDir, imageCachePath: join(rootDir, "images.json") };
}

// Local tasks were copied in at run creation; dataset tasks download here.
async function harborSourceDir(row: HarborTaskRow, rootDir: string): Promise<string> {
  const sourceDir = join(rootDir, row.instance_id, "source");
  if ("_harbor_local" in row) return sourceDir;
  await downloadHarborTask({
    dataset: row._harbor_dataset,
    revision: row._harbor_revision,
    taskDir: row._harbor_task_dir,
    destDir: sourceDir,
  });
  return sourceDir;
}

interface HarborTaskResources {
  sourceDir: string;
  spec: HarborTaskSpec;
  // The agent's environment, and the separate verifier's when it has one.
  agent: HarborSandboxImage;
  verifier: HarborSandboxImage | undefined;
}

async function harborTaskResources(
  row: HarborTaskRow,
  outDir: string,
  sandbox: SandboxProvider,
  onLog: (line: string) => void,
): Promise<HarborTaskResources> {
  const { rootDir, imageCachePath } = harborResourceDirs(outDir);
  const sourceDir = await harborSourceDir(row, rootDir);
  const spec = await readHarborTaskSpec(sourceDir);
  // The verifier gets the agent's resources; E2B fixes them at template build.
  const image = {
    sandbox,
    appName: DEFAULT_MODAL_APP,
    cpus: spec.cpus,
    memoryMb: spec.memoryMb,
    cachePath: imageCachePath,
    onLog,
  };
  const separate = spec.verifier.separate;
  const [agent, verifier] = await Promise.all([
    ensureHarborImage({ ...image, image: spec.image, workdir: spec.workdir }),
    separate === undefined
      ? undefined
      : ensureHarborImage({
        ...image,
        image: separate.image,
        workdir: separate.workdir,
        sidecarImages: Object.values(separate.sidecars).map((service) => String(service["image"])),
      }),
  ]);
  return { sourceDir, spec, agent, verifier };
}

/**
 * Downloads task sources and builds every Harbor task's Modal images before
 * the task loop starts, so image builds overlap each other instead of
 * stalling the run one group at a time. Idempotent across resumes.
 */
export async function ensureHarborTaskResources(options: {
  rows: SwebenchTaskRow[];
  outDir: string;
  sandbox: SandboxProvider;
  logger: ProgressLogger;
  concurrency?: number | undefined;
}): Promise<void> {
  // Epochs repeat tasks; sources and images are prepared once per task.
  const harborRows = [
    ...new Map(
      options.rows
        .filter((row) => row["_task_source"] === "harbor")
        .map((row) => [String(row["instance_id"]), row] as const),
    ).values(),
  ];
  if (harborRows.length === 0) return;
  options.logger.update({
    phase: "preparing harbor tasks",
    lastEvent: `fetching ${harborRows.length} Harbor tasks and building images`,
  });
  await mapWithConcurrency(
    harborRows,
    options.concurrency ?? DEFAULT_HARBOR_IMAGE_BUILD_CONCURRENCY,
    async (untypedRow) => {
      const row = requiredHarborRow(untypedRow);
      const { agent } = await harborTaskResources(row, options.outDir, options.sandbox, (line) =>
        options.logger.update({ lastEvent: line }),
      );
      options.logger.update({ lastEvent: `harbor task ${row.instance_id} ready (${agent.imageId})` });
    },
  );
}

/**
 * The agent starts in the task image at its workdir with the task's
 * instruction as the prompt and the workdir's AGENTS.md (pi's project context
 * files) in its system prompt, acting as [agent].user with the environment's MCP
 * servers as extra tools. The healthcheck command is the one-time setup baked
 * into the root snapshot. Nothing is uploaded: the image already holds the
 * task's files.
 */
export async function prepareHarborTask(options: {
  row: SwebenchTaskRow;
  outDir: string;
  sandbox: SandboxProvider;
  uploadExcludes: string[];
  logger: ProgressLogger;
  appendStatus: (record: Record<string, unknown>) => Promise<void>;
}): Promise<PreparedTask> {
  const row = requiredHarborRow(options.row);
  const { sourceDir, spec, agent, verifier } = await harborTaskResources(
    row,
    options.outDir,
    options.sandbox,
    (line) => options.logger.update({ lastEvent: line }),
  );
  if (options.sandbox === "e2b" && spec.mcpServers.length > 0) {
    throw new Error(`Harbor task ${row.instance_id} has MCP servers, which need config.sandbox "modal"`);
  }
  const task = { environment: "harbor", taskId: row.instance_id };
  const instructions = agentInstructions(agent.contextFiles);
  const modal: ModalSandboxConfig = {
    appName: DEFAULT_MODAL_APP,
    baseImage: agent.imageId,
    ...(options.sandbox === "e2b" ? { template: agent.imageId, env: agent.env } : {}),
    timeoutMs: DEFAULT_SANDBOX_SESSION_TIMEOUT_MS,
    workdir: agent.workdir,
    cpu: spec.cpus,
    memoryMiB: spec.memoryMb,
    ...(spec.mcpServers.length === 0 ? {} : { encryptedPorts: mcpServerPorts(spec.mcpServers) }),
    snapshotTtlMs: DEFAULT_SWEBENCH_SNAPSHOT_TTL_MS,
  };
  const setupCommands = spec.setupCommand === undefined ? [] : [spec.setupCommand];
  const startCommands = row._harbor_start_command === undefined ? [] : [row._harbor_start_command];
  let rootSnapshotCache: PreparedTask["rootSnapshotCache"];
  try {
    rootSnapshotCache = await buildRootSnapshotCache({
      cachePath: rootSnapshotCachePath(options.outDir),
      task,
      workingDir: undefined,
      message: spec.instruction,
      instructions,
      modal,
      setupCommands,
      uploadExcludes: options.uploadExcludes,
    });
  } catch (error) {
    options.logger.warn("Snapshot cache disabled for Harbor task", {
      taskId: row.instance_id,
      cause: error instanceof Error ? error.message : String(error),
    });
    await options.appendStatus({
      event: "snapshot_cache_disabled",
      taskId: row.instance_id,
      reason: "key_construction_failed",
    });
  }
  return {
    task,
    message: spec.instruction,
    instructions,
    modal,
    setupCommands,
    startCommands,
    agentUser: spec.agentUser,
    mcpServers: spec.mcpServers,
    rootSnapshotCache,
    verify: harborVerifier({ taskDir: sourceDir, spec, workdir: agent.workdir, verifier, startCommands }),
  };
}

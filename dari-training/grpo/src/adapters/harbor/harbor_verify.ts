// Harbor's verifier, run against a trajectory's final snapshot: collect steps
// and artifacts from the agent's environment, then tests/test.sh as the
// verifier user, in that environment or in a separate one built from tests/.
// The score is whatever test.sh wrote to /logs/verifier/reward.txt or
// reward.json; a run that writes neither is not scored.
import { mkdtemp, readFile, rm } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join } from "node:path";

import type { SandboxTestResult, SandboxVerifier } from "../../agent/types.js";
import type { SandboxHandle } from "../../sandbox/runtime.js";
import { runStartCommands, terminateQuietly } from "../../sandbox/sandboxOps.js";
import { sandboxCleanupTimeoutMs } from "../../sandbox/timeouts.js";
import { withTimeout } from "../../utils/concurrency.js";
import { runCommand } from "../../utils/process.js";
import { elapsedMs } from "../../utils/time.js";
import { START_DOCKERD, type HarborSandboxImage } from "./harbor_image.js";
import type { HarborTaskSpec } from "./harbor_spec.js";

const TRANSFER_PATH = "/tmp/dari-harbor-transfer.b64";
const OUTPUT_DIR = "/tmp/dari-harbor-verifier";
// Room for sandbox round trips around the task's own time limits.
const EXEC_GRACE_MS = 60_000;
// Long enough for slow sidecars (Snuba bootstraps ClickHouse) to turn healthy.
const SIDECAR_START_TIMEOUT_MS = 10 * 60_000;
const SIDECAR_COMPOSE_PATH = "/harbor/sidecars.json";

export function harborVerifier(options: {
  taskDir: string;
  spec: HarborTaskSpec;
  workdir: string;
  // The separate verifier environment, when the task has one.
  verifier: HarborSandboxImage | undefined;
  startCommands: string[];
}): SandboxVerifier {
  const { spec } = options;
  return async ({ manager, snapshotId, operationTimeoutMs, finalMessage }) => {
    const started = process.hrtime.bigint();
    const sandboxes: SandboxHandle[] = [];
    const create = async (imageId: string, env?: Record<string, string>): Promise<SandboxHandle> => {
      const sandbox = await withTimeout(
        manager.createSandboxFromSnapshot(imageId, { env }),
        operationTimeoutMs,
        `Harbor verifier sandbox creation timed out for ${imageId}`,
      );
      sandboxes.push(sandbox);
      return sandbox;
    };
    try {
      const agent = await create(snapshotId);
      await runStartCommands(agent, options.startCommands, options.workdir, operationTimeoutMs);
      await writeAgentLog(agent, finalMessage);
      for (const step of spec.verifier.collect) {
        const result = await runAs(agent, step.command, { user: step.user, workdir: options.workdir, timeoutMs: step.timeoutMs });
        if (result.exitCode !== 0) {
          throw new Error(`Harbor verifier.collect exited ${result.exitCode}: ${tail(result.stderr || result.stdout)}`);
        }
      }
      let verifier = agent;
      let workdir = options.workdir;
      if (options.verifier !== undefined) {
        const artifacts = spec.artifacts.length === 0 ? undefined : await readArtifacts(agent, spec.artifacts);
        verifier = await create(options.verifier.imageId, options.verifier.env);
        workdir = options.verifier.workdir;
        if (artifacts !== undefined) await extractArchive(verifier, artifacts, "/");
        await startSidecars(verifier, spec.verifier.separate?.sidecars ?? {});
      } else {
        await extractArchive(verifier, await localArchive(join(options.taskDir, "tests")), "/tests");
      }
      await runChecked(verifier, "mkdir -p /logs/verifier && chmod 777 /logs/verifier && chmod -R a+rX /tests");
      const test = await runAs(verifier, "bash /tests/test.sh", {
        user: spec.verifier.user,
        workdir,
        timeoutMs: spec.verifier.timeoutMs,
        env: spec.verifier.env,
        // In compose, main has its own PID namespace: test.sh's pkill of its
        // user's processes must not reach sidecars that share that uid.
        ownPidNamespace: Object.keys(spec.verifier.separate?.sidecars ?? {}).length > 0 && verifier !== agent,
      });
      const reward = await runChecked(
        verifier,
        "cd /logs/verifier && if [ -f reward.txt ]; then echo txt; cat reward.txt; " +
          "elif [ -f reward.json ]; then echo json; cat reward.json; else echo none; fi",
      );
      const score = parseHarborReward(reward.stdout, test);
      return {
        passed: score >= 1,
        score,
        exitCode: test.exitCode,
        stdout: test.stdout,
        stderr: test.stderr,
        durationMs: elapsedMs(started),
      };
    } finally {
      for (const sandbox of sandboxes) {
        await terminateQuietly(sandbox, sandboxCleanupTimeoutMs(operationTimeoutMs));
      }
    }
  };
}

/**
 * Harbor agents log to /logs/agent, and graders that judge the answer itself
 * read the agent's last message there, as the text event of Harbor's OpenCode
 * log.
 */
async function writeAgentLog(sandbox: SandboxHandle, finalMessage: string | undefined): Promise<void> {
  await runChecked(sandbox, "mkdir -p /logs/agent && chmod 777 /logs/agent");
  if (finalMessage === undefined) return;
  await sandbox.filesystem.writeText(
    `${JSON.stringify({ type: "text", part: { type: "text", text: finalMessage } })}\n`,
    "/logs/agent/pi.txt",
  );
}

/** `kind\ncontent` from the reward probe, as a score in [0, 1]. */
export function parseHarborReward(
  probe: string,
  test: { exitCode: number | null; stdout: string; stderr: string },
): number {
  const newline = probe.indexOf("\n");
  const kind = (newline === -1 ? probe : probe.slice(0, newline)).trim();
  const content = newline === -1 ? "" : probe.slice(newline + 1).trim();
  let value: unknown;
  if (kind === "txt") value = content === "" ? Number.NaN : Number(content);
  else if (kind === "json") value = (JSON.parse(content) as Record<string, unknown>)["reward"];
  else {
    throw new Error(
      `Harbor verifier wrote no reward (test.sh exited ${test.exitCode}): ${tail(test.stderr || test.stdout)}`,
    );
  }
  if (typeof value !== "number" || !Number.isFinite(value) || value < 0 || value > 1) {
    throw new Error(`Harbor reward must be a number in [0, 1], got ${JSON.stringify(content)}`);
  }
  return value;
}

// Runs `command` as `user` under the task's time limit, with output kept in
// files so long verifier logs never ride an exec stream.
async function runAs(
  sandbox: SandboxHandle,
  command: string,
  options: {
    user: string;
    workdir: string;
    timeoutMs: number;
    env?: Record<string, string> | undefined;
    ownPidNamespace?: boolean | undefined;
  },
): Promise<{ exitCode: number; stdout: string; stderr: string }> {
  const env = Object.entries(options.env ?? {}).map(([key, value]) => `${key}=${shellQuote(value)}`);
  const asUser = [
    ...(options.ownPidNamespace ? ["unshare", "--pid", "--fork", "--mount-proc"] : []),
    ...(options.user === "root" ? [] : ["runuser", "-u", shellQuote(options.user), "--"]),
  ];
  const seconds = Math.max(1, Math.ceil(options.timeoutMs / 1000));
  const script = [
    `mkdir -p ${OUTPUT_DIR} && chmod 777 ${OUTPUT_DIR}`,
    `cd ${shellQuote(options.workdir)} || exit 1`,
    `timeout ${seconds}s ${[...asUser, "env", ...env, "bash", "-c", shellQuote(command)].join(" ")} ` +
      `>${OUTPUT_DIR}/stdout 2>${OUTPUT_DIR}/stderr`,
    `echo $? >${OUTPUT_DIR}/exit`,
  ].join("\n");
  const wait = options.timeoutMs + EXEC_GRACE_MS;
  const process = await sandbox.exec(["bash", "-c", script], { mode: "text", timeoutMs: wait });
  // The command is bounded by `timeout` inside the sandbox, so outliving it
  // means the sandbox stopped responding: infrastructure, retried by the caller.
  await withTimeout(process.wait(), wait, `Harbor verifier sandbox stopped responding: ${command}`);
  const [stdout, stderr, exit] = await Promise.all([
    sandbox.filesystem.readText(`${OUTPUT_DIR}/stdout`),
    sandbox.filesystem.readText(`${OUTPUT_DIR}/stderr`),
    sandbox.filesystem.readText(`${OUTPUT_DIR}/exit`),
  ]);
  const exitCode = Number.parseInt(exit.trim(), 10);
  if (!Number.isInteger(exitCode)) throw new Error(`Harbor verifier command wrote no exit code: ${command}`);
  return { exitCode, stdout, stderr };
}

/**
 * Runs the compose sidecars the way Harbor's DinD environments do: every
 * service on the host network, with each other service's name resolving to
 * 127.0.0.1, healthy before the tests start. The verifier sandbox is `main`
 * itself, so it only needs the names in /etc/hosts.
 */
async function startSidecars(
  verifier: SandboxHandle,
  sidecars: Record<string, Record<string, unknown>>,
): Promise<void> {
  const names = Object.keys(sidecars);
  if (names.length === 0) return;
  const services = Object.fromEntries(
    Object.entries(sidecars).map(([name, config]) => {
      const { depends_on: _dependsOn, ...service } = config;
      return [name, {
        ...service,
        network_mode: "host",
        extra_hosts: ["main", ...names].filter((other) => other !== name).map((other) => `${other}:127.0.0.1`),
      }];
    }),
  );
  await runChecked(verifier, `mkdir -p /harbor`);
  await verifier.filesystem.writeText(JSON.stringify({ services }), SIDECAR_COMPOSE_PATH);
  // The names go into /etc/hosts before startup: host-networked containers
  // start from the host's hosts file, and some Docker versions ignore
  // extra_hosts with host networking, so healthchecks that reach another
  // sidecar by name need them already there.
  await runChecked(
    verifier,
    `echo '127.0.0.1 ${["main", ...names].join(" ")}' >> /etc/hosts && ${START_DOCKERD} && ` +
      `docker compose -p harbor -f ${SIDECAR_COMPOSE_PATH} up -d --wait`,
    SIDECAR_START_TIMEOUT_MS,
  );
}

async function runChecked(
  sandbox: SandboxHandle,
  command: string,
  timeoutMs = EXEC_GRACE_MS,
): Promise<{ stdout: string }> {
  const process = await sandbox.exec(["bash", "-c", command], { mode: "text", timeoutMs });
  const [stdout, stderr, exitCode] = await withTimeout(
    Promise.all([process.stdout.readText(), process.stderr.readText(), process.wait()]),
    timeoutMs,
    `Harbor verifier sandbox stopped responding: ${command}`,
  );
  if (exitCode !== 0) throw new Error(`Harbor verifier command exited ${exitCode}: ${command}: ${tail(stderr)}`);
  return { stdout };
}

// Artifacts move between environments as one base64 tarball of absolute paths.
async function readArtifacts(sandbox: SandboxHandle, paths: string[]): Promise<string> {
  await runChecked(sandbox, `tar -czPf - ${paths.map(shellQuote).join(" ")} | base64 -w0 >${TRANSFER_PATH}`);
  return await sandbox.filesystem.readText(TRANSFER_PATH);
}

async function extractArchive(sandbox: SandboxHandle, base64: string, directory: string): Promise<void> {
  await sandbox.filesystem.writeText(base64, TRANSFER_PATH);
  await runChecked(
    sandbox,
    `mkdir -p ${shellQuote(directory)} && base64 -d ${TRANSFER_PATH} | tar -xzPf - -C ${shellQuote(directory)} && rm -f ${TRANSFER_PATH}`,
  );
}

async function localArchive(directory: string): Promise<string> {
  const scratch = await mkdtemp(join(tmpdir(), "dari-harbor-"));
  try {
    const archive = join(scratch, "archive.tar.gz");
    await runCommand("tar", ["-czf", archive, "-C", directory, "."], { timeoutMs: 300_000 });
    return (await readFile(archive)).toString("base64");
  } finally {
    await rm(scratch, { recursive: true, force: true });
  }
}

function shellQuote(value: string): string {
  return `'${value.replace(/'/g, `'"'"'`)}'`;
}

function tail(text: string, characters = 2000): string {
  return text.length <= characters ? text : text.slice(text.length - characters);
}

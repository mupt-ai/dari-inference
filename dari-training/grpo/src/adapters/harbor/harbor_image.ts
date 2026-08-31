import { createHash } from "node:crypto";
import { createReadStream, existsSync } from "node:fs";
import { readFile, writeFile } from "node:fs/promises";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";

import { pathExists, readJson, writeTextAtomically } from "../../storage/json.js";
import { AsyncMutex } from "../../utils/concurrency.js";
import { hashJson } from "../../utils/hash.js";
import { runCommand } from "../../utils/process.js";

const HARBOR_IMAGE_BRIDGE = "harbor_image_bridge.py";
const IMAGE_JSON_MARKER = "HARBOR_IMAGE_JSON ";
const DEFAULT_IMAGE_BUILD_TIMEOUT_MS = 90 * 60 * 1_000;

// The environment Dockerfile ends as the `agent` user for Harbor's own
// runners. Sandbox verification here needs root (verifier user creation,
// base.git access, /app ownership swaps), and the verifier user must exist,
// so every task image gets the same trailer before it is built.
//
// Trust boundary: with root as the sandbox user, agent turns could in
// principle tamper with /opt/selfbench/base.git and forge their own grading —
// same-sandbox verification cannot be adversary-proof. That is accepted here
// because GRPO reward reaches only the routing policy (which picks models,
// not actions inside the sandbox); the executor models never see the reward
// signal, so nothing in the loop is optimizing against the verifier. Running
// untrusted or reward-coupled agents requires Harbor's separate verifier
// environment instead.
const DOCKERFILE_TRAILER = `
USER root
RUN id verifier >/dev/null 2>&1 || useradd --create-home --shell /bin/bash verifier
WORKDIR /app
`;

export const HARBOR_AUGMENTED_DOCKERFILE = "Dockerfile.dari-training";

interface HarborImageCache {
  schemaVersion: 1;
  kind: "harbor_modal_image_cache";
  images: Record<string, { imageId: string; contentKey: string }>;
}

const cacheMutex = new AsyncMutex();

/**
 * Builds (or reuses) the Modal image for one Harbor task's environment and
 * returns its Modal image id. Builds run through the Python Modal SDK because
 * the sandbox client can only consume already-built images; results are keyed
 * by the Dockerfile and repo archive content so reruns are free.
 */
export async function ensureHarborImage(options: {
  taskId: string;
  sourceDir: string;
  appName: string;
  environment?: string | undefined;
  cachePath: string;
  buildTimeoutMs?: number | undefined;
  onLog?: ((line: string) => void) | undefined;
}): Promise<string> {
  const environmentDir = join(options.sourceDir, "environment");
  const dockerfileText = await readFile(join(environmentDir, "Dockerfile"), "utf8");
  const augmented = dockerfileText.trimEnd() + "\n" + DOCKERFILE_TRAILER;
  const augmentedPath = join(environmentDir, HARBOR_AUGMENTED_DOCKERFILE);
  await writeFile(augmentedPath, augmented);

  const contentKey = hashJson({
    kind: "harbor_modal_image_key",
    dockerfileSha256: sha256Text(augmented),
    repoArchiveSha256: await sha256File(join(environmentDir, "repo.tar.gz")),
    appName: options.appName,
    environment: options.environment ?? null,
  });

  const cached = await cacheMutex.runExclusive(async () => {
    const cache = await readImageCache(options.cachePath);
    const entry = cache.images[options.taskId];
    return entry !== undefined && entry.contentKey === contentKey ? entry.imageId : undefined;
  });
  if (cached !== undefined) return cached;

  const bridge = harborImageBridgeCommand();
  const args = [
    ...bridge.args,
    "--app-name",
    options.appName,
    "--dockerfile",
    HARBOR_AUGMENTED_DOCKERFILE,
    "--context",
    environmentDir,
    ...(options.environment === undefined ? [] : ["--environment", options.environment]),
  ];
  const result = await runCommand(bridge.command, args, {
    timeoutMs: options.buildTimeoutMs ?? DEFAULT_IMAGE_BUILD_TIMEOUT_MS,
    check: false,
  });
  if (result.exitCode !== 0) {
    throw new Error(
      `Harbor image build failed for ${options.taskId} (exit ${result.exitCode})\n` +
        `${tail(result.stderr || result.stdout, 4000)}`,
    );
  }
  const imageId = parseImageId(result.stdout);
  options.onLog?.(`built Modal image ${imageId} for ${options.taskId}`);

  await cacheMutex.runExclusive(async () => {
    const cache = await readImageCache(options.cachePath);
    cache.images[options.taskId] = { imageId, contentKey };
    await writeTextAtomically(options.cachePath, `${JSON.stringify(cache, null, 2)}\n`);
  });
  return imageId;
}

function parseImageId(stdout: string): string {
  const line = stdout
    .split(/\r?\n/)
    .reverse()
    .find((candidate) => candidate.startsWith(IMAGE_JSON_MARKER));
  if (line === undefined) {
    throw new Error("Harbor image bridge produced no image id marker");
  }
  const parsed = JSON.parse(line.slice(IMAGE_JSON_MARKER.length)) as { imageId?: unknown };
  if (typeof parsed.imageId !== "string" || !parsed.imageId.startsWith("im-")) {
    throw new Error(`Harbor image bridge returned an invalid image id: ${String(parsed.imageId)}`);
  }
  return parsed.imageId;
}

async function readImageCache(cachePath: string): Promise<HarborImageCache> {
  if (!(await pathExists(cachePath))) {
    return { schemaVersion: 1, kind: "harbor_modal_image_cache", images: {} };
  }
  const cache = await readJson<HarborImageCache>(cachePath);
  if (cache.schemaVersion !== 1 || cache.kind !== "harbor_modal_image_cache") {
    throw new Error(`Unsupported Harbor image cache at ${cachePath}`);
  }
  return cache;
}

function harborImageBridgeCommand(): { command: string; args: string[] } {
  const scriptPath = harborImageBridgePath();
  const python = process.env["HARBOR_MODAL_PYTHON"];
  if (python !== undefined && python.length > 0) return { command: python, args: [scriptPath] };
  const packageSpec = process.env["HARBOR_MODAL_PACKAGE"] ?? "modal";
  return { command: "uv", args: ["run", "--with", packageSpec, "python", scriptPath] };
}

function harborImageBridgePath(): string {
  const moduleDir = dirname(fileURLToPath(import.meta.url));
  const candidates = [
    join(moduleDir, HARBOR_IMAGE_BRIDGE),
    join(process.cwd(), "src", "adapters", "harbor", HARBOR_IMAGE_BRIDGE),
  ];
  return candidates.find((candidate) => existsSync(candidate)) ?? candidates[0]!;
}

function sha256Text(value: string): string {
  return createHash("sha256").update(value).digest("hex");
}

async function sha256File(path: string): Promise<string> {
  const hash = createHash("sha256");
  for await (const chunk of createReadStream(path)) hash.update(chunk as Buffer);
  return hash.digest("hex");
}

function tail(text: string, characters: number): string {
  return text.length <= characters ? text : text.slice(text.length - characters);
}

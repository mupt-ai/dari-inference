import { existsSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";

import { pathExists, readJson, writeTextAtomically } from "../../storage/json.js";
import { AsyncMutex } from "../../utils/concurrency.js";
import { hashDirectoryContents, hashJson } from "../../utils/hash.js";
import { runCommand } from "../../utils/process.js";
import type { HarborImage } from "./harbor_spec.js";

const HARBOR_IMAGE_BRIDGE = "harbor_image_bridge.py";
const IMAGE_JSON_MARKER = "HARBOR_IMAGE_JSON ";
const DEFAULT_IMAGE_BUILD_TIMEOUT_MS = 90 * 60 * 1_000;

// A built image and its working directory (the image's WORKDIR).
export interface HarborModalImage {
  imageId: string;
  workdir: string;
}

interface HarborImageCache {
  schemaVersion: 3;
  kind: "harbor_modal_image_cache";
  // By content key: tasks sharing an image build it once.
  images: Record<string, HarborModalImage>;
}

const cacheMutex = new AsyncMutex();
const inFlight = new Map<string, Promise<HarborModalImage>>();

/**
 * Builds (or reuses) the Modal image for a Harbor environment. Builds run through the Python Modal SDK because the sandbox
 * client can only consume already-built images; results are keyed by the
 * registry reference or the build context's content, so reruns are free.
 */
export async function ensureHarborImage(options: {
  image: HarborImage;
  appName: string;
  environment?: string | undefined;
  cachePath: string;
  buildTimeoutMs?: number | undefined;
  onLog?: ((line: string) => void) | undefined;
}): Promise<HarborModalImage> {
  const contentKey = hashJson({
    kind: "harbor_modal_image_key",
    source: options.image.kind === "registry"
      ? { registry: options.image.ref }
      : { contextSha256: await hashDirectoryContents(options.image.contextDir) },
    appName: options.appName,
    environment: options.environment ?? null,
  });
  let pending = inFlight.get(contentKey);
  if (pending === undefined) {
    pending = buildOrReuse(contentKey, options).finally(() => inFlight.delete(contentKey));
    inFlight.set(contentKey, pending);
  }
  return await pending;
}

async function buildOrReuse(
  contentKey: string,
  options: Parameters<typeof ensureHarborImage>[0],
): Promise<HarborModalImage> {
  const cached = await cacheMutex.runExclusive(
    async () => (await readImageCache(options.cachePath)).images[contentKey],
  );
  if (cached !== undefined) return cached;

  const bridge = harborImageBridgeCommand();
  const args = [
    ...bridge.args,
    "--app-name",
    options.appName,
    ...(options.image.kind === "registry"
      ? ["--registry", options.image.ref]
      : ["--context", options.image.contextDir]),
    ...(options.environment === undefined ? [] : ["--environment", options.environment]),
  ];
  const label = options.image.kind === "registry" ? options.image.ref : options.image.contextDir;
  const result = await runCommand(bridge.command, args, {
    timeoutMs: options.buildTimeoutMs ?? DEFAULT_IMAGE_BUILD_TIMEOUT_MS,
    check: false,
  });
  if (result.exitCode !== 0) {
    throw new Error(
      `Harbor image build failed for ${label} (exit ${result.exitCode})\n` +
        `${tail(result.stderr || result.stdout, 4000)}`,
    );
  }
  const image = parseImage(result.stdout);
  options.onLog?.(`built Modal image ${image.imageId} for ${label}`);

  await cacheMutex.runExclusive(async () => {
    const cache = await readImageCache(options.cachePath);
    cache.images[contentKey] = image;
    await writeTextAtomically(options.cachePath, `${JSON.stringify(cache, null, 2)}\n`);
  });
  return image;
}

function parseImage(stdout: string): HarborModalImage {
  const line = stdout
    .split(/\r?\n/)
    .reverse()
    .find((candidate) => candidate.startsWith(IMAGE_JSON_MARKER));
  if (line === undefined) {
    throw new Error("Harbor image bridge produced no image id marker");
  }
  const parsed = JSON.parse(line.slice(IMAGE_JSON_MARKER.length)) as { imageId?: unknown; workdir?: unknown };
  if (typeof parsed.imageId !== "string" || !parsed.imageId.startsWith("im-")) {
    throw new Error(`Harbor image bridge returned an invalid image id: ${String(parsed.imageId)}`);
  }
  if (typeof parsed.workdir !== "string" || !parsed.workdir.startsWith("/")) {
    throw new Error(`Harbor image bridge returned an invalid workdir: ${String(parsed.workdir)}`);
  }
  return { imageId: parsed.imageId, workdir: parsed.workdir };
}

async function readImageCache(cachePath: string): Promise<HarborImageCache> {
  if (!(await pathExists(cachePath))) {
    return { schemaVersion: 3, kind: "harbor_modal_image_cache", images: {} };
  }
  const cache = await readJson<HarborImageCache>(cachePath);
  if (cache.schemaVersion !== 3 || cache.kind !== "harbor_modal_image_cache") {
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

function tail(text: string, characters: number): string {
  return text.length <= characters ? text : text.slice(text.length - characters);
}

import { existsSync } from "node:fs";
import { readFile } from "node:fs/promises";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";

import { Sandbox, Template } from "e2b";

import type { SandboxProvider } from "../../config.js";
import {
  buildE2BTemplate as buildTemplate,
  E2B_TEMPLATE_CPU_COUNT,
  E2B_TEMPLATE_MEMORY_MB,
  isRetryableE2BFailure,
  isSandboxLimit,
  SANDBOX_LIMIT_MAX_WAIT_MS,
  SANDBOX_LIMIT_RETRY_MS,
} from "../../e2b/E2BSandboxManager.js";
import { pathExists, readJson, writeTextAtomically } from "../../storage/json.js";
import { AsyncMutex } from "../../utils/concurrency.js";
import { hashDirectoryContents, hashJson } from "../../utils/hash.js";
import { runCommand } from "../../utils/process.js";
import type { ContextFile } from "../../agent/defaults.js";
import type { HarborImage } from "./harbor_spec.js";

const HARBOR_IMAGE_BRIDGE = "harbor_image_bridge.py";
const IMAGE_JSON_MARKER = "HARBOR_IMAGE_JSON ";
const DEFAULT_IMAGE_BUILD_TIMEOUT_MS = 90 * 60 * 1_000;
const E2B_PROBE_TIMEOUT_MS = 5 * 60 * 1_000;
// Transient E2B failures (dropped connections, 5xx) retried per probe.
const PROBE_ATTEMPTS = 5;
// Starts the Docker daemon in the background and waits for it to answer.
export const START_DOCKERD =
  "(dockerd >/var/log/dockerd.log 2>&1 &) && for i in $(seq 1 60); do docker info >/dev/null 2>&1 && break; sleep 1; done && docker info >/dev/null";
// E2B refuses templates above 8 GiB without a support request; larger task
// requests run at the cap.
const E2B_MAX_MEMORY_MB = 8192;
// Part of every E2B template name; bump it when the template recipe changes so
// stale templates are never reused.
const E2B_TEMPLATE_RECIPE = 4;
// Docker semantics E2B templates lack. E2B's base adds a uid-1000 "user"
// before the Dockerfile runs, so the image's own first user (often
// hard-coded as 1000) would land on 1001; it moves above useradd's range
// (UID_MAX 60000) first. And E2B
// keeps Dockerfile ENV for the build only, so the build's final environment
// is saved and handed to every sandbox started from the template.
const FREE_UID_1000 =
  "if id -u user >/dev/null 2>&1 && [ \"$(id -u user)\" = 1000 ]; then usermod -u 61000 user && groupmod -g 61000 user; fi";
const IMAGE_ENV_PATH = "/etc/dari-harbor-image-env";
// Values the build's shell or E2B's build sandbox set, not the image: Docker
// sets its own per process and host, and E2B sets E2B_* for each sandbox.
const RUNTIME_ONLY_ENV = new Set(["PWD", "OLDPWD", "SHLVL", "_", "HOSTNAME", "USER", "LOGNAME", "SHELL", "PS1"]);
// What pi loads as project context: in the working directory and each of its
// ancestors, the first of these names that is a file. Prints them farthest
// first, the order pi puts them in the system prompt.
const CONTEXT_FILE_NAMES = ["AGENTS.override.md", "AGENTS.md", "AGENTS.MD", "CLAUDE.md", "CLAUDE.MD"];
export const FIND_CONTEXT_FILES =
  `d=$(pwd); found=""; while :; do for f in ${CONTEXT_FILE_NAMES.join(" ")}; do ` +
  `if [ -f "$d/$f" ]; then found="$d/$f\n$found"; break; fi; done; ` +
  `[ "$d" = / ] && break; d=$(dirname "$d"); done; printf '%b' "$found"`;

// A built image (a Modal image id or an E2B template name), its working
// directory (the task's workdir, else the image's WORKDIR), and the project
// context files pi would load there.
export interface HarborSandboxImage {
  imageId: string;
  workdir: string;
  contextFiles: ContextFile[];
  // E2B: the image's environment, as Docker would give every process in it.
  env?: Record<string, string> | undefined;
}

interface HarborImageCache {
  schemaVersion: 5;
  kind: "harbor_image_cache";
  // By content key: tasks sharing an image build it once.
  images: Record<string, HarborSandboxImage>;
}

const cacheMutex = new AsyncMutex();
const inFlight = new Map<string, Promise<HarborSandboxImage>>();

/**
 * Builds (or reuses) the sandbox image for a Harbor environment: a Modal image
 * through the Python Modal SDK (the sandbox client can only consume built
 * images), or an E2B template, whose CPU and memory are fixed at build.
 * Results are keyed by the registry reference or the build context's content,
 * so reruns are free.
 */
export async function ensureHarborImage(options: {
  sandbox: SandboxProvider;
  image: HarborImage;
  appName: string;
  environment?: string | undefined;
  workdir?: string | undefined;
  cpus?: number | undefined;
  memoryMb?: number | undefined;
  // Compose sidecar images to run beside this image under Docker; E2B only.
  sidecarImages?: string[] | undefined;
  cachePath: string;
  buildTimeoutMs?: number | undefined;
  onLog?: ((line: string) => void) | undefined;
}): Promise<HarborSandboxImage> {
  const sidecarImages = options.sidecarImages ?? [];
  if (sidecarImages.length > 0 && options.sandbox !== "e2b") {
    throw new Error('Harbor compose sidecars need config.sandbox "e2b"');
  }
  const contentKey = hashJson({
    kind: "harbor_image_key",
    sandbox: options.sandbox,
    source: options.image.kind === "registry"
      ? { registry: options.image.ref }
      : { contextSha256: await hashDirectoryContents(options.image.contextDir) },
    ...(options.sandbox === "e2b"
      ? { cpus: options.cpus ?? null, memoryMb: options.memoryMb ?? null, recipe: E2B_TEMPLATE_RECIPE }
      : { appName: options.appName, environment: options.environment ?? null }),
    workdir: options.workdir ?? null,
    ...(sidecarImages.length === 0 ? {} : { sidecarImages }),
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
): Promise<HarborSandboxImage> {
  const cached = await cacheMutex.runExclusive(
    async () => (await readImageCache(options.cachePath)).images[contentKey],
  );
  if (cached !== undefined) return cached;

  const image = options.sandbox === "e2b"
    ? await buildE2BTemplate(`dari-harbor-${contentKey.replace(/^sha256:/, "").slice(0, 20)}`, options)
    : await buildModalImage(options);
  await cacheMutex.runExclusive(async () => {
    const cache = await readImageCache(options.cachePath);
    cache.images[contentKey] = image;
    await writeTextAtomically(options.cachePath, `${JSON.stringify(cache, null, 2)}\n`);
  });
  return image;
}

// Templates are named by content, so every run shares one build per image.
async function buildE2BTemplate(
  name: string,
  options: Parameters<typeof ensureHarborImage>[0],
): Promise<HarborSandboxImage> {
  try {
    return await probeE2BTemplate(name);
  } catch (error) {
    // Never built, or every build failed: E2B keeps a failed template's name
    // but has no built tag to start.
    if (!(error instanceof Error && /\b404\b/.test(error.message))) throw error;
  }
  const source = options.image.kind === "registry"
    ? Template().fromImage(options.image.ref).setUser("root").runCmd(FREE_UID_1000)
    : Template({ fileContextPath: options.image.contextDir }).fromDockerfile(
      e2bDockerfile(await readFile(join(options.image.contextDir, "Dockerfile"), "utf8")),
    );
  const sidecarImages = options.sidecarImages ?? [];
  const withSidecars = sidecarImages.length === 0
    ? source.setUser("root")
    : source.setUser("root")
      .runCmd(`curl -fsSL https://get.docker.com | sh`)
      .runCmd(`${START_DOCKERD} && ${sidecarImages.map((image) => `docker pull ${shellQuote(image)}`).join(" && ")} && (pkill dockerd || true) && sleep 3`);
  const saved = withSidecars.runCmd(`env -0 > ${IMAGE_ENV_PATH}`);
  const template = options.workdir === undefined ? saved : saved.setWorkdir(options.workdir);
  await buildTemplate(template, name, {
    cpuCount: options.cpus ?? E2B_TEMPLATE_CPU_COUNT,
    memoryMB: Math.min(options.memoryMb ?? E2B_TEMPLATE_MEMORY_MB, E2B_MAX_MEMORY_MB),
    ...(options.onLog === undefined ? {} : { onBuildLogs: (entry) => options.onLog!(entry.toString()) }),
  });
  options.onLog?.(`built E2B template ${name}`);
  return await probeE2BTemplate(name);
}

// Reads the template's working directory and pi's project context files.
async function probeE2BTemplate(name: string): Promise<HarborSandboxImage> {
  let sandbox: Sandbox;
  const waitUntil = Date.now() + SANDBOX_LIMIT_MAX_WAIT_MS;
  for (let attempt = 1; ; attempt += 1) {
    try {
      sandbox = await Sandbox.create(name, { timeoutMs: E2B_PROBE_TIMEOUT_MS });
      break;
    } catch (error) {
      if (isSandboxLimit(error) && Date.now() < waitUntil) {
        attempt -= 1;
      } else if (!isRetryableE2BFailure(error) || attempt >= PROBE_ATTEMPTS) {
        throw error;
      }
      await new Promise((resolve) => setTimeout(resolve, SANDBOX_LIMIT_RETRY_MS));
    }
  }
  try {
    const run = async (command: string) =>
      (await sandbox.commands.run(command, { timeoutMs: E2B_PROBE_TIMEOUT_MS })).stdout;
    const workdir = (await run("pwd")).trim();
    const paths = (await run(FIND_CONTEXT_FILES)).split("\n").filter(Boolean);
    const contextFiles = await Promise.all(
      paths.map(async (path) => ({ path, content: await sandbox.files.read(path) })),
    );
    const env = Object.fromEntries(
      (await sandbox.files.read(IMAGE_ENV_PATH)).split("\0").flatMap((entry) => {
        const equals = entry.indexOf("=");
        const key = entry.slice(0, equals);
        return equals > 0 && !RUNTIME_ONLY_ENV.has(key) && !key.startsWith("E2B_")
          ? [[key, entry.slice(equals + 1)]]
          : [];
      }),
    );
    return { imageId: name, workdir, contextFiles, env };
  } finally {
    await sandbox.kill().catch(() => undefined);
  }
}

/**
 * E2B's Dockerfile reader keeps the quotes around an ENV value, so
 * `ENV PYTHONHASHSEED="0"` sets the value `"0"`. Unquotes plain values, the
 * way Docker reads them; anything with spaces, quotes, escapes, or `$` is left
 * for E2B as written.
 */
export function e2bDockerfile(content: string): string {
  return content.replace(/^(FROM\s.*)$/m, (from) => `${from}\nUSER root\nRUN ${FREE_UID_1000}`).replace(
    /^(ENV\s+[A-Za-z_][A-Za-z0-9_]*)(=|\s+)"([^"\s\\$]*)"\s*$/gm,
    (_line, head: string, separator: string, value: string) => `${head}${separator.trim() === "" ? " " : "="}${value}`,
  );
}

async function buildModalImage(
  options: Parameters<typeof ensureHarborImage>[0],
): Promise<HarborSandboxImage> {
  const bridge = harborImageBridgeCommand();
  const args = [
    ...bridge.args,
    "--app-name",
    options.appName,
    ...(options.image.kind === "registry"
      ? ["--registry", options.image.ref]
      : ["--context", options.image.contextDir]),
    ...(options.environment === undefined ? [] : ["--environment", options.environment]),
    ...(options.workdir === undefined ? [] : ["--workdir", options.workdir]),
    "--find-context-files",
    FIND_CONTEXT_FILES,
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
  return image;
}

function parseImage(stdout: string): HarborSandboxImage {
  const line = stdout
    .split(/\r?\n/)
    .reverse()
    .find((candidate) => candidate.startsWith(IMAGE_JSON_MARKER));
  if (line === undefined) {
    throw new Error("Harbor image bridge produced no image id marker");
  }
  const parsed = JSON.parse(line.slice(IMAGE_JSON_MARKER.length)) as {
    imageId?: unknown;
    workdir?: unknown;
    contextFiles?: unknown;
  };
  if (typeof parsed.imageId !== "string" || !parsed.imageId.startsWith("im-")) {
    throw new Error(`Harbor image bridge returned an invalid image id: ${String(parsed.imageId)}`);
  }
  if (typeof parsed.workdir !== "string" || !parsed.workdir.startsWith("/")) {
    throw new Error(`Harbor image bridge returned an invalid workdir: ${String(parsed.workdir)}`);
  }
  if (!Array.isArray(parsed.contextFiles) || !parsed.contextFiles.every(isContextFile)) {
    throw new Error("Harbor image bridge returned invalid context files");
  }
  return { imageId: parsed.imageId, workdir: parsed.workdir, contextFiles: parsed.contextFiles };
}

function isContextFile(value: unknown): value is ContextFile {
  const file = value as Partial<ContextFile> | null;
  return typeof file?.path === "string" && typeof file.content === "string";
}

async function readImageCache(cachePath: string): Promise<HarborImageCache> {
  if (!(await pathExists(cachePath))) {
    return { schemaVersion: 5, kind: "harbor_image_cache", images: {} };
  }
  const cache = await readJson<HarborImageCache>(cachePath);
  if (cache.schemaVersion !== 5 || cache.kind !== "harbor_image_cache") {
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

function shellQuote(value: string): string {
  return `'${value.replaceAll("'", `'\\''`)}'`;
}

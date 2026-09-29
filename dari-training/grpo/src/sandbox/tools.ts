import { randomUUID } from "node:crypto";
import { readFile as readHostFile } from "node:fs/promises";
import { posix as path } from "node:path";
import type { AgentTool, AgentToolResult } from "@earendil-works/pi-agent-core";
import {
  createBashTool,
  createBashToolDefinition,
  createEditTool,
  createEditToolDefinition,
  createReadTool,
  createReadToolDefinition,
  createWriteTool,
  createWriteToolDefinition,
  type BashOperations,
  type EditOperations,
  type ReadOperations,
  type WriteOperations,
} from "@earendil-works/pi-coding-agent";
import type { SandboxHandle } from "./runtime.js";
import { minPositiveTimeoutMs, withTimeout } from "../utils/concurrency.js";

export interface SandboxToolSpec {
  name: string;
  description?: string | undefined;
  parametersSchema?: unknown;
}

export interface SandboxToolOptions {
  sandbox: SandboxHandle;
  workdir: string;
  defaultTimeoutMs?: number | undefined;
  operationTimeoutMs?: number | undefined;
  // The tools act as this user: commands run as it and files it writes are
  // its own. Root when absent.
  user?: string | undefined;
}

export function createSandboxTools(options: SandboxToolOptions): AgentTool<any>[] {
  const workdir = normalizeWorkdir(options.workdir);
  return [
    createReadTool(workdir, { autoResizeImages: false, operations: createSandboxReadOperations(options, workdir) }),
    createWriteTool(workdir, { operations: createSandboxWriteOperations(options, workdir) }),
    createEditTool(workdir, { operations: createSandboxEditOperations(options, workdir) }),
    createSandboxBashTool(options, workdir),
  ] as unknown as AgentTool<any>[];
}

export function getSandboxToolSpecs(): SandboxToolSpec[] {
  return [createReadToolDefinition("/"), createWriteToolDefinition("/"), createEditToolDefinition("/"), createBashToolDefinition("/")].map(
    (tool) => ({
      name: tool.name,
      description: tool.description,
      parametersSchema: tool.parameters,
    }),
  );
}

function createSandboxReadOperations(options: SandboxToolOptions, workdir: string): ReadOperations {
  return {
    access: async (absolutePath) => {
      await withToolTimeout(options, options.sandbox.filesystem.stat(assertInsideWorkdir(workdir, absolutePath)), `read access timed out for ${absolutePath}`);
    },
    readFile: async (absolutePath) => {
      const remotePath = assertInsideWorkdir(workdir, absolutePath);
      const stat = await withToolTimeout(options, options.sandbox.filesystem.stat(remotePath), `read stat timed out for ${absolutePath}`);
      if (stat.type === "directory") {
        const entries = await withToolTimeout(options, options.sandbox.filesystem.listFiles(remotePath), `directory listing timed out for ${absolutePath}`);
        return Buffer.from(entries.map((entry) => `${entry.type}\t${entry.name}`).join("\n"), "utf8");
      }
      const bytes = await withToolTimeout(options, options.sandbox.filesystem.readBytes(remotePath), `file read timed out for ${absolutePath}`);
      return Buffer.from(bytes);
    },
    detectImageMimeType: async (absolutePath) => supportedImageMimeType(absolutePath),
  };
}

function createSandboxWriteOperations(options: SandboxToolOptions, workdir: string): WriteOperations {
  return {
    mkdir: async (absolutePath) => {
      const remotePath = assertInsideWorkdir(workdir, absolutePath);
      await withToolTimeout(
        options,
        options.sandbox.filesystem.makeDirectory(remotePath, { createParents: true }),
        `directory creation timed out for ${absolutePath}`,
      );
      await giveToUser(options, workdir, remotePath);
    },
    writeFile: async (absolutePath, content) => {
      const remotePath = assertInsideWorkdir(workdir, absolutePath);
      await withToolTimeout(options, options.sandbox.filesystem.writeText(content, remotePath), `file write timed out for ${absolutePath}`);
      await giveToUser(options, workdir, remotePath);
    },
  };
}

function createSandboxEditOperations(options: SandboxToolOptions, workdir: string): EditOperations {
  return {
    access: async (absolutePath) => {
      const stat = await withToolTimeout(options, options.sandbox.filesystem.stat(assertInsideWorkdir(workdir, absolutePath)), `edit access timed out for ${absolutePath}`);
      if (stat.type === "directory") throw new Error("Cannot edit a directory");
    },
    readFile: async (absolutePath) => {
      const bytes = await withToolTimeout(options, options.sandbox.filesystem.readBytes(assertInsideWorkdir(workdir, absolutePath)), `edit read timed out for ${absolutePath}`);
      return Buffer.from(bytes);
    },
    writeFile: async (absolutePath, content) => {
      const remotePath = assertInsideWorkdir(workdir, absolutePath);
      await withToolTimeout(options, options.sandbox.filesystem.writeText(content, remotePath), `edit write timed out for ${absolutePath}`);
      await giveToUser(options, workdir, remotePath);
    },
  };
}

function createSandboxBashTool(options: SandboxToolOptions, workdir: string): AgentTool<any> {
  const tool = createBashTool(workdir, { operations: createSandboxBashOperations(options, workdir) });
  return {
    ...tool,
    execute: async (toolCallId: string, params: any, signal?: AbortSignal, onUpdate?: any) => {
      try {
        const result = await tool.execute(toolCallId, params, signal, onUpdate);
        return await localizeBashFullOutput(options, workdir, result);
      } catch (error) {
        throw await localizeBashError(options, workdir, error);
      }
    },
  } as unknown as AgentTool<any>;
}

function createSandboxBashOperations(options: SandboxToolOptions, workdir: string): BashOperations {
  return {
    exec: async (command, cwd, { onData, signal, timeout }) => {
      if (signal?.aborted) throw new Error("aborted");
      const timeoutMs = timeout === undefined ? options.defaultTimeoutMs : timeout * 1000;
      return await withTimeout(
        (async () => {
          const asUser = options.user === undefined ? [] : ["runuser", "-u", options.user, "--"];
          const process = await options.sandbox.exec([...asUser, "bash", "-lc", command], {
            mode: "text",
            workdir: assertInsideWorkdir(workdir, cwd),
            ...(timeoutMs === undefined ? {} : { timeoutMs }),
          });
          const [stdout, stderr, exitCode] = await Promise.all([process.stdout.readText(), process.stderr.readText(), process.wait()]);
          if (stdout) onData(Buffer.from(stdout, "utf8"));
          if (stderr) onData(Buffer.from(stderr, "utf8"));
          if (signal?.aborted) throw new Error("aborted");
          return { exitCode };
        })(),
        minPositiveTimeoutMs([timeoutMs, options.operationTimeoutMs]),
        `bash tool command timed out: ${commandSummary(command)}`,
      );
    },
  };
}

async function localizeBashFullOutput<T>(
  options: SandboxToolOptions,
  workdir: string,
  result: AgentToolResult<T>,
): Promise<AgentToolResult<T>> {
  const details = isRecord(result.details) ? result.details : undefined;
  const hostPath = typeof details?.fullOutputPath === "string" ? details.fullOutputPath : undefined;
  if (!hostPath) return result;

  const remotePath = await copyHostOutputToSandbox(options, workdir, hostPath).catch(() => undefined);
  if (!remotePath) return result;
  return {
    ...result,
    content: result.content.map((content) =>
      content.type === "text" ? { ...content, text: content.text.replaceAll(hostPath, remotePath) } : content,
    ),
    details: { ...result.details, fullOutputPath: remotePath },
  };
}

async function localizeBashError(options: SandboxToolOptions, workdir: string, error: unknown): Promise<unknown> {
  if (!(error instanceof Error)) return error;
  const hostPath = extractFullOutputPath(error.message);
  if (!hostPath) return error;

  const remotePath = await copyHostOutputToSandbox(options, workdir, hostPath).catch(() => undefined);
  if (!remotePath) return error;
  const localized = new Error(error.message.replaceAll(hostPath, remotePath));
  if (error.stack !== undefined) localized.stack = error.stack.replaceAll(hostPath, remotePath);
  return localized;
}

function extractFullOutputPath(message: string): string | undefined {
  const match = message.match(/Full output: (\/[^\]\n]+)/);
  return match?.[1]?.trim();
}

async function copyHostOutputToSandbox(options: SandboxToolOptions, workdir: string, hostPath: string): Promise<string> {
  const remoteDir = path.join(workdir, ".dari-training");
  const remotePath = path.join(remoteDir, `bash-output-${randomUUID()}.txt`);
  await withToolTimeout(options, options.sandbox.filesystem.makeDirectory(remoteDir, { createParents: true }), "bash output directory creation timed out");
  await withToolTimeout(
    options,
    options.sandbox.filesystem.writeText(await readHostFile(hostPath, "utf8"), remotePath),
    "bash output localization timed out",
  );
  return remotePath;
}

// Files the tools write as root become the agent user's, with any directories
// created above them inside the workdir.
async function giveToUser(options: SandboxToolOptions, workdir: string, path: string): Promise<void> {
  if (options.user === undefined) return;
  const script = 'p="$1"; while [ "$p" != "$2" ] && [ "$p" != / ]; do ' +
    'if [ "$(stat -c %u "$p")" = 0 ]; then chown "$3": "$p" || exit 1; fi; p=$(dirname "$p"); done';
  const process = await withToolTimeout(
    options,
    options.sandbox.exec(["bash", "-c", script, "chown", path, workdir, options.user], { mode: "text" }),
    `ownership change timed out for ${path}`,
  );
  const [stderr, exitCode] = await Promise.all([process.stderr.readText(), process.wait()]);
  if (exitCode !== 0) throw new Error(`Could not give ${path} to ${options.user}: ${stderr.trim()}`);
}

async function withToolTimeout<T>(options: SandboxToolOptions, operation: PromiseLike<T>, message: string): Promise<T> {
  return await withTimeout(operation, minPositiveTimeoutMs([options.defaultTimeoutMs, options.operationTimeoutMs]), message);
}

function commandSummary(command: string): string {
  const normalized = command.replace(/\s+/g, " ").trim();
  return normalized.length > 120 ? `${normalized.slice(0, 117)}...` : normalized;
}

function normalizeWorkdir(workdir: string): string {
  return path.resolve("/", workdir);
}

function assertInsideWorkdir(workdir: string, absolutePath: string): string {
  const candidate = path.resolve("/", absolutePath);
  if (workdir !== "/" && candidate !== workdir && !candidate.startsWith(`${workdir}/`)) {
    throw new Error(`Path escapes sandbox workdir: ${absolutePath}`);
  }
  return candidate;
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return Boolean(value) && typeof value === "object" && !Array.isArray(value);
}

function supportedImageMimeType(filePath: string): string | undefined {
  const extension = path.extname(filePath).toLowerCase();
  if (extension === ".png") return "image/png";
  if (extension === ".jpg" || extension === ".jpeg") return "image/jpeg";
  if (extension === ".gif") return "image/gif";
  if (extension === ".webp") return "image/webp";
  return undefined;
}

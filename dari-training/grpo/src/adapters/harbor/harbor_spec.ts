// A Harbor task directory, read the way Harbor reads it: task.toml for the
// environment, agent, and verifier settings; instruction.md for the prompt;
// environment/ for the agent image; tests/ for the verifier.
import { existsSync } from "node:fs";
import { readFile } from "node:fs/promises";
import { join } from "node:path";

import { parse as parseToml } from "smol-toml";
import { parse as parseYaml } from "yaml";

export type HarborImage =
  | { kind: "registry"; ref: string }
  // A Dockerfile and its build context.
  | { kind: "dockerfile"; contextDir: string };

export interface HarborCollectStep {
  user: string;
  timeoutMs: number;
  command: string;
}

// A streamable-HTTP MCP server the task's environment runs for the agent.
export interface HarborMcpServer {
  name: string;
  url: string;
}

export interface HarborTaskSpec {
  name: string;
  instruction: string;
  // [agent].user: the agent's tools act as this user; root when absent.
  agentUser: string | undefined;
  mcpServers: HarborMcpServer[];
  image: HarborImage;
  // environment.workdir; the image's WORKDIR when absent.
  workdir: string | undefined;
  cpus: number | undefined;
  memoryMb: number | undefined;
  // environment.healthcheck.command: one-time setup before the agent starts.
  setupCommand: string | undefined;
  verifier: {
    timeoutMs: number;
    user: string;
    env: Record<string, string>;
    // environment_mode = "separate": grading runs in its own environment,
    // built from tests/, after `collect` gathers `artifacts` from the agent's.
    separate: {
      image: HarborImage;
      workdir: string | undefined;
      // tests/docker-compose.yaml's services besides main, which Harbor runs
      // beside the verifier on one host network.
      sidecars: Record<string, Record<string, unknown>>;
    } | undefined;
    collect: HarborCollectStep[];
  };
  artifacts: string[];
}

const DEFAULT_VERIFIER_TIMEOUT_SEC = 600;

export async function readHarborTaskSpec(
  taskDir: string,
  env: Record<string, string | undefined> = process.env,
): Promise<HarborTaskSpec> {
  const toml = parseToml(await readFile(join(taskDir, "task.toml"), "utf8")) as Record<string, unknown>;
  const task = table(toml["task"]);
  const environment = table(toml["environment"]);
  const verifier = table(toml["verifier"]);
  const agent = table(toml["agent"]);
  const image = harborImage(environment, join(taskDir, "environment"));
  const verifierEnvironment = table(verifier["environment"]);
  const separateImage = verifier["environment_mode"] === "separate"
    ? harborImage(verifierEnvironment, join(taskDir, "tests"))
    : undefined;
  if (existsSync(join(taskDir, "environment", "docker-compose.yaml"))) {
    throw new Error("environment/docker-compose.yaml is not supported; only a separate verifier's sidecars are");
  }
  return {
    name: optionalString(task["name"]) ?? taskDir,
    instruction: await readFile(join(taskDir, "instruction.md"), "utf8"),
    agentUser: optionalString(agent["user"]),
    mcpServers: (Array.isArray(environment["mcp_servers"]) ? environment["mcp_servers"] : []).map((raw, index) => {
      const server = table(raw);
      const label = `environment.mcp_servers[${index}]`;
      const name = optionalString(server["name"]);
      const url = optionalString(server["url"]);
      if (name === undefined || url === undefined) throw new Error(`${label} needs a name and a url`);
      const transport = server["transport"] ?? "streamable-http";
      if (transport !== "streamable-http" && transport !== "http") {
        throw new Error(`${label}.transport ${String(transport)} is not supported; only streamable-http is`);
      }
      return { name, url };
    }),
    image,
    workdir: optionalString(environment["workdir"]),
    cpus: optionalPositive(environment["cpus"], "environment.cpus"),
    memoryMb: optionalPositive(environment["memory_mb"], "environment.memory_mb"),
    setupCommand: optionalString(table(environment["healthcheck"])["command"]),
    verifier: {
      timeoutMs: seconds(verifier["timeout_sec"] ?? DEFAULT_VERIFIER_TIMEOUT_SEC, "verifier.timeout_sec"),
      user: optionalString(verifier["user"]) ?? "root",
      env: substituteEnv(table(verifier["env"]), env),
      separate: separateImage === undefined
        ? undefined
        : {
          image: separateImage,
          workdir: optionalString(verifierEnvironment["workdir"]),
          sidecars: await composeSidecars(join(taskDir, "tests", "docker-compose.yaml")),
        },
      collect: (Array.isArray(verifier["collect"]) ? verifier["collect"] : []).map((raw, index) => {
        const step = table(raw);
        const command = optionalString(step["command"]);
        if (command === undefined) throw new Error(`verifier.collect[${index}].command is missing`);
        return {
          user: optionalString(step["user"]) ?? "root",
          timeoutMs: seconds(step["timeout_sec"] ?? DEFAULT_VERIFIER_TIMEOUT_SEC, "verifier.collect.timeout_sec"),
          command,
        };
      }),
    },
    artifacts: (Array.isArray(toml["artifacts"]) ? toml["artifacts"] : []).map((path) => {
      if (typeof path !== "string" || !path.startsWith("/")) {
        throw new Error("task.toml artifacts must be absolute paths");
      }
      return path;
    }),
  };
}

/**
 * The services a compose file runs beside `main`. `main` is the verifier
 * itself, so it may only build the directory's Dockerfile and wait on the
 * others; anything else it sets would be lost.
 */
async function composeSidecars(path: string): Promise<Record<string, Record<string, unknown>>> {
  if (!existsSync(path)) return {};
  const services = table(table(parseYaml(await readFile(path, "utf8")))["services"]);
  const { main, ...sidecars } = services;
  const extra = Object.keys(table(main)).filter((key) => key !== "build" && key !== "depends_on");
  if (main === undefined || extra.length > 0) {
    throw new Error(`${path}: main must exist and set only build and depends_on (found ${extra.join(", ")})`);
  }
  return Object.fromEntries(
    Object.entries(sidecars).map(([name, service]) => {
      const config = table(service);
      if (typeof config["image"] !== "string" || "build" in config) {
        throw new Error(`${path}: sidecar ${name} must run a registry image`);
      }
      return [name, config];
    }),
  );
}

// A pinned registry image runs as is; otherwise the directory's Dockerfile is built.
function harborImage(environment: Record<string, unknown>, contextDir: string): HarborImage {
  const ref = optionalString(environment["docker_image"]);
  if (ref !== undefined) return { kind: "registry", ref };
  if (!existsSync(join(contextDir, "Dockerfile"))) {
    throw new Error(`${contextDir} has neither a docker_image nor a Dockerfile`);
  }
  return { kind: "dockerfile", contextDir };
}

/**
 * Harbor's `${NAME}` and `${NAME:-default}` references in verifier env. A
 * reference with no default and no value fails now rather than as a verifier
 * that silently runs without its judge key.
 */
export function substituteEnv(
  values: Record<string, unknown>,
  env: Record<string, string | undefined>,
): Record<string, string> {
  return Object.fromEntries(
    Object.entries(values).map(([key, raw]) => {
      if (typeof raw !== "string") throw new Error(`verifier.env.${key} must be a string`);
      const value = raw.replace(/\$\{([A-Za-z_][A-Za-z0-9_]*)(?::-([^}]*))?\}/g, (_match, name: string, fallback?: string) => {
        const found = env[name];
        if (found !== undefined && found.length > 0) return found;
        if (fallback !== undefined) return fallback;
        throw new Error(`verifier.env.${key} needs ${name} in the environment`);
      });
      return [key, value];
    }),
  );
}

function table(value: unknown): Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value)
    ? value as Record<string, unknown>
    : {};
}

function optionalString(value: unknown): string | undefined {
  return typeof value === "string" && value.length > 0 ? value : undefined;
}

function optionalPositive(value: unknown, label: string): number | undefined {
  if (value === undefined) return undefined;
  if (typeof value !== "number" || !Number.isFinite(value) || value <= 0) {
    throw new Error(`task.toml ${label} must be a positive number`);
  }
  return value;
}

function seconds(value: unknown, label: string): number {
  if (typeof value !== "number" || !Number.isFinite(value) || value <= 0) {
    throw new Error(`task.toml ${label} must be a positive number of seconds`);
  }
  return Math.round(value * 1000);
}

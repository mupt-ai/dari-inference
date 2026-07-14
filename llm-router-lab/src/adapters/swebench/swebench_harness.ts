import { existsSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";
import { runCommand, type CommandResult, type RunCommandOptions } from "../../utils/process.js";
import type { SwebenchTaskRow } from "./swebench_rows.js";

const DEFAULT_SWEBENCH_PACKAGE = "swebench==4.1.0";
const DEFAULT_HARNESS_TIMEOUT_MS = 120_000;
const SWEBENCH_HARNESS_BRIDGE = "swebench_harness_bridge.py";

type SwebenchHarnessMode = "test-spec" | "eval-result";

export interface OfficialSwebenchTestSpec {
  schemaVersion: 1;
  kind: "official_swebench_test_spec";
  instanceId: string;
  repo: string;
  version: string;
  evalScript: string;
  evalScriptList: string[];
  testDirectives: string[];
  failToPass: string[];
  passToPass: string[];
}

type CommandRunner = (command: string, args: string[], options?: RunCommandOptions) => Promise<CommandResult>;

export async function buildOfficialSwebenchTestSpec(
  row: SwebenchTaskRow,
  options: { runner?: CommandRunner | undefined; timeoutMs?: number | undefined } = {},
): Promise<OfficialSwebenchTestSpec> {
  const runner = options.runner ?? runCommand;
  const command = swebenchHarnessCommand("test-spec");
  const result = await runner(command.command, command.args, {
    input: JSON.stringify(row),
    timeoutMs: options.timeoutMs ?? DEFAULT_HARNESS_TIMEOUT_MS,
  });
  return parseOfficialSwebenchTestSpec(result.stdout);
}

export interface OfficialSwebenchEvalResult {
  schemaVersion: 1;
  kind: "official_swebench_eval_result";
  found: boolean;
  resolved: boolean;
  resolution: string;
  badCodes: string[];
  statusMapCount: number;
  report?: unknown;
}

export async function parseOfficialSwebenchEvalResult(
  options: { row: SwebenchTaskRow; stdout: string; stderr: string },
  parserOptions: { runner?: CommandRunner | undefined; timeoutMs?: number | undefined } = {},
): Promise<OfficialSwebenchEvalResult> {
  const runner = parserOptions.runner ?? runCommand;
  const command = swebenchHarnessCommand("eval-result");
  const result = await runner(command.command, command.args, {
    input: JSON.stringify(options),
    timeoutMs: parserOptions.timeoutMs ?? DEFAULT_HARNESS_TIMEOUT_MS,
  });
  return parseOfficialSwebenchEvalResultPayload(result.stdout);
}

export function swebenchHarnessCommand(mode: SwebenchHarnessMode = "test-spec"): { command: string; args: string[] } {
  const scriptPath = swebenchHarnessBridgePath();
  const python = process.env.SWEBENCH_HARNESS_PYTHON;
  if (python !== undefined && python.length > 0) return { command: python, args: [scriptPath, mode] };

  if (process.env.SWEBENCH_HARNESS_USE_UV === "0") {
    return { command: process.env.PYTHON ?? "python3", args: [scriptPath, mode] };
  }

  const packageSpec = process.env.SWEBENCH_HARNESS_PACKAGE ?? DEFAULT_SWEBENCH_PACKAGE;
  return { command: "uv", args: ["run", "--with", packageSpec, "python", scriptPath, mode] };
}

export function swebenchPythonCommand(script: string): { command: string; args: string[] } {
  const python = process.env.SWEBENCH_HARNESS_PYTHON;
  if (python !== undefined && python.length > 0) return { command: python, args: ["-c", script] };

  if (process.env.SWEBENCH_HARNESS_USE_UV === "0") {
    return { command: process.env.PYTHON ?? "python3", args: ["-c", script] };
  }

  const packageSpec = process.env.SWEBENCH_HARNESS_PACKAGE ?? DEFAULT_SWEBENCH_PACKAGE;
  return { command: "uv", args: ["run", "--with", packageSpec, "python", "-c", script] };
}

function swebenchHarnessBridgePath(): string {
  const moduleDir = dirname(fileURLToPath(import.meta.url));
  const candidates = [
    join(moduleDir, SWEBENCH_HARNESS_BRIDGE),
    join(process.cwd(), "src", "adapters", "swebench", SWEBENCH_HARNESS_BRIDGE),
  ];
  return candidates.find((candidate) => existsSync(candidate)) ?? candidates[0]!;
}

function parseOfficialSwebenchTestSpec(stdout: string): OfficialSwebenchTestSpec {
  const raw = parseHarnessJson(stdout);
  if (raw.schemaVersion !== 1 || raw.kind !== "official_swebench_test_spec") {
    throw new Error("Official SWE-bench harness output has an unexpected schema");
  }
  return {
    schemaVersion: 1,
    kind: "official_swebench_test_spec",
    instanceId: requiredString(raw, "instanceId"),
    repo: requiredString(raw, "repo"),
    version: requiredString(raw, "version"),
    evalScript: requiredString(raw, "evalScript"),
    evalScriptList: requiredStringArray(raw, "evalScriptList"),
    testDirectives: requiredStringArray(raw, "testDirectives"),
    failToPass: requiredStringArray(raw, "failToPass"),
    passToPass: requiredStringArray(raw, "passToPass"),
  };
}

function parseOfficialSwebenchEvalResultPayload(stdout: string): OfficialSwebenchEvalResult {
  const raw = parseHarnessJson(stdout);
  if (raw.schemaVersion !== 1 || raw.kind !== "official_swebench_eval_result") {
    throw new Error("Official SWE-bench eval parser output has an unexpected schema");
  }
  return {
    schemaVersion: 1,
    kind: "official_swebench_eval_result",
    found: requiredBoolean(raw, "found"),
    resolved: requiredBoolean(raw, "resolved"),
    resolution: requiredString(raw, "resolution"),
    badCodes: requiredStringArray(raw, "badCodes"),
    statusMapCount: requiredNumber(raw, "statusMapCount"),
    ...(raw.report === undefined ? {} : { report: raw.report }),
  };
}

function parseHarnessJson(stdout: string): Record<string, unknown> {
  const trimmed = stdout.trim();
  if (trimmed.length === 0) throw new Error("Official SWE-bench harness returned no output");
  const raw = JSON.parse(trimmed) as unknown;
  if (!isRecord(raw)) throw new Error("Official SWE-bench harness output must be a JSON object");
  return raw;
}

function requiredString(record: Record<string, unknown>, key: string): string {
  const value = record[key];
  if (typeof value !== "string" || value.length === 0) throw new Error(`Official SWE-bench harness output ${key} must be a non-empty string`);
  return value;
}

function requiredStringArray(record: Record<string, unknown>, key: string): string[] {
  const value = record[key];
  if (!Array.isArray(value) || value.some((entry) => typeof entry !== "string")) {
    throw new Error(`Official SWE-bench harness output ${key} must be an array of strings`);
  }
  return value;
}

function requiredBoolean(record: Record<string, unknown>, key: string): boolean {
  const value = record[key];
  if (typeof value !== "boolean") throw new Error(`Official SWE-bench harness output ${key} must be a boolean`);
  return value;
}

function requiredNumber(record: Record<string, unknown>, key: string): number {
  const value = record[key];
  if (typeof value !== "number") throw new Error(`Official SWE-bench harness output ${key} must be a number`);
  return value;
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return Boolean(value) && typeof value === "object" && !Array.isArray(value);
}

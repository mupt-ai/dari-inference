import { clearScreenDown, cursorTo, moveCursor } from "node:readline";
import { inspect } from "node:util";

export type ProgressLogLevel = "info" | "warn" | "error" | "success";

export type ProgressWritable = NodeJS.WritableStream & {
  columns?: number | undefined;
  isTTY?: boolean | undefined;
};

export interface ProgressLoggerOptions {
  title: string;
  stream?: ProgressWritable | undefined;
  enabled?: boolean | undefined;
  verbose?: boolean | undefined;
  env?: NodeJS.ProcessEnv | undefined;
  clock?: (() => Date) | undefined;
  nowMs?: (() => number) | undefined;
}

export interface ProgressLoggerState {
  phase?: string | undefined;
  taskIndex?: number | undefined;
  taskTotal?: number | undefined;
  currentTask?: string | undefined;
  lastEvent?: string | undefined;
  completed?: number | undefined;
  failed?: number | undefined;
  skipped?: number | undefined;
  latestError?: string | undefined;
}

export type LogFields = Record<string, unknown>;

export interface FormatErrorOptions {
  verbose?: boolean | undefined;
  env?: NodeJS.ProcessEnv | undefined;
  maxLength?: number | undefined;
}

const DEFAULT_PANEL_WIDTH = 100;
const MIN_PANEL_WIDTH = 72;
const DEFAULT_FIELD_MAX_LENGTH = 220;
const SECRET_ENV_NAME = /(api[_-]?key|token|secret|password|credential|authorization|auth|fireworks|modal[_-]?key|modal[_-]?secret)/i;
const SHELL_ASSIGNMENT = /\b([A-Za-z_][A-Za-z0-9_]*)(\s*=\s*)([^\s'"`]+)/g;
const BEARER_TOKEN = /\b(Bearer|token)\s+([A-Za-z0-9._~+\-/=]{8,})/gi;
const COMMON_PROVIDER_KEY = /\b(sk-[A-Za-z0-9_-]{12,}|claude-[A-Za-z0-9_-]{12,}|xox[baprs]-[A-Za-z0-9-]{12,})\b/g;

export class ProgressLogger {
  private readonly stream: ProgressWritable;
  private readonly env: NodeJS.ProcessEnv;
  private readonly clock: () => Date;
  private readonly nowMs: () => number;
  private readonly startedAtMs: number;
  private readonly dynamic: boolean;
  private readonly state: ProgressLoggerState = {};
  private renderedLines = 0;
  private closed = false;
  private cursorHidden = false;
  private readonly exitCleanup: () => void;

  constructor(private readonly options: ProgressLoggerOptions) {
    this.stream = options.stream ?? process.stdout;
    this.env = options.env ?? process.env;
    this.clock = options.clock ?? (() => new Date());
    this.nowMs = options.nowMs ?? (() => Date.now());
    this.startedAtMs = this.nowMs();
    this.dynamic = (options.enabled ?? true) && this.stream.isTTY === true && !this.env.CI;
    this.exitCleanup = () => this.restoreCursorOnly();

    if (this.dynamic) {
      this.hideCursor();
      process.once("exit", this.exitCleanup);
    }
  }

  get isDynamic(): boolean {
    return this.dynamic;
  }

  get elapsedMs(): number {
    return Math.max(0, this.nowMs() - this.startedAtMs);
  }

  update(patch: ProgressLoggerState): void {
    Object.assign(this.state, patch);
    this.render();
  }

  phase(phase: string, message = phase, fields?: LogFields | undefined): void {
    this.state.phase = phase;
    this.state.lastEvent = message;
    this.log("info", message, fields);
  }

  info(message: string, fields?: LogFields | undefined): void {
    this.log("info", message, fields);
  }

  warn(message: string, fields?: LogFields | undefined): void {
    this.log("warn", message, fields);
  }

  error(message: string, fields?: LogFields | undefined): void {
    this.log("error", message, fields);
  }

  success(message: string, fields?: LogFields | undefined): void {
    this.log("success", message, fields);
  }

  log(level: ProgressLogLevel, message: string, fields?: LogFields | undefined): void {
    if (this.dynamic) this.clearPanel();
    const timestamp = this.clock().toISOString();
    const prefix = `[${timestamp}] ${level.toUpperCase().padEnd(7)}`;
    const line = `${prefix} ${sanitizeForLog(message, this.env)}${formatFields(fields, this.env)}`;
    this.stream.write(`${line}\n`);
    this.render();
  }

  close(): void {
    if (this.closed) return;
    if (this.dynamic) {
      this.clearPanel();
      this.restoreCursorOnly();
      process.off("exit", this.exitCleanup);
    }
    this.closed = true;
  }

  private render(): void {
    if (!this.dynamic || this.closed) return;
    this.clearPanel();
    const lines = this.panelLines();
    this.stream.write(`${lines.join("\n")}\n`);
    this.renderedLines = lines.length;
  }

  private clearPanel(): void {
    if (!this.dynamic || this.renderedLines === 0) return;
    moveCursor(this.stream, 0, -this.renderedLines);
    cursorTo(this.stream, 0);
    clearScreenDown(this.stream);
    this.renderedLines = 0;
  }

  private panelLines(): string[] {
    const width = panelWidth(this.stream.columns);
    const inner = width - 4;
    const completed = this.state.completed ?? 0;
    const failed = this.state.failed ?? 0;
    const skipped = this.state.skipped ?? 0;
    const taskTotal = this.state.taskTotal ?? 0;
    const done = Math.min(taskTotal, completed + failed + skipped);
    const currentTask = this.state.currentTask ?? "waiting";
    const taskLabel = this.state.taskIndex === undefined || this.state.taskTotal === undefined ? currentTask : `${this.state.taskIndex + 1}/${this.state.taskTotal} ${currentTask}`;
    const bar = progressBar(done, taskTotal, 22);
    const phase = this.state.phase ?? "starting";
    const lastEvent = this.state.lastEvent ?? "initializing";
    const topTitle = ` ${this.options.title} `;
    const top = `┌─${topTitle}${"─".repeat(Math.max(0, width - topTitle.length - 3))}┐`;
    const bottom = `└${"─".repeat(width - 2)}┘`;
    const lines = [
      top,
      panelBody(`Phase: ${phase}  •  Elapsed: ${formatDuration(this.elapsedMs)}`, inner, this.env),
      panelBody(`Task: ${taskLabel}`, inner, this.env),
      panelBody(`Progress: ${bar} ${taskTotal === 0 ? "0/0" : `${done}/${taskTotal}`}  •  Passed: ${completed}  Failed: ${failed}  Skipped: ${skipped}`, inner, this.env),
      panelBody(`Last: ${lastEvent}`, inner, this.env),
    ];
    if (this.state.latestError) lines.push(panelBody(`Latest error: ${this.state.latestError}`, inner, this.env));
    lines.push(bottom);
    return lines;
  }

  private hideCursor(): void {
    if (this.cursorHidden) return;
    this.stream.write("\u001B[?25l");
    this.cursorHidden = true;
  }

  private restoreCursorOnly(): void {
    if (!this.cursorHidden) return;
    this.stream.write("\u001B[?25h");
    this.cursorHidden = false;
  }
}

export function formatErrorForLog(error: unknown, options: FormatErrorOptions = {}): string {
  const message = errorMessage(error);
  const actionable = actionableError(message);
  const verboseText = error instanceof Error && error.stack ? `${actionable}\n${error.stack}` : actionable;
  const raw = options.verbose ? verboseText : actionable;
  return truncate(sanitizeForLog(raw, options.env), options.maxLength ?? (options.verbose ? 4_000 : 700));
}

export function sanitizeForLog(value: unknown, env: NodeJS.ProcessEnv = process.env): string {
  let text = typeof value === "string" ? value : inspect(value, { depth: 3, breakLength: Infinity, compact: true });
  text = text.replace(/[\r\n\t]+/g, " ");
  text = text.replace(SHELL_ASSIGNMENT, (match, key: string, sep: string) => (SECRET_ENV_NAME.test(key) ? `${key}${sep}<redacted>` : match));
  text = text.replace(BEARER_TOKEN, (_match, prefix: string) => `${prefix} <redacted>`);
  text = text.replace(COMMON_PROVIDER_KEY, "<redacted>");

  for (const [name, secret] of Object.entries(env)) {
    if (!secret || secret.length < 8 || !SECRET_ENV_NAME.test(name)) continue;
    text = text.split(secret).join("<redacted>");
  }

  return text;
}

export function truncate(value: string, maxLength: number): string {
  if (value.length <= maxLength) return value;
  if (maxLength <= 1) return "…";
  return `${value.slice(0, maxLength - 1)}…`;
}

export function formatDuration(ms: number): string {
  const totalSeconds = Math.max(0, Math.floor(ms / 1000));
  const hours = Math.floor(totalSeconds / 3600);
  const minutes = Math.floor((totalSeconds % 3600) / 60);
  const seconds = totalSeconds % 60;
  if (hours > 0) return `${hours}:${pad2(minutes)}:${pad2(seconds)}`;
  return `${minutes}:${pad2(seconds)}`;
}

function formatFields(fields: LogFields | undefined, env: NodeJS.ProcessEnv): string {
  if (!fields) return "";
  const rendered = Object.entries(fields)
    .filter(([, value]) => value !== undefined)
    .map(([key, value]) => `${key}=${formatFieldValue(value, env)}`);
  return rendered.length === 0 ? "" : ` ${rendered.join(" ")}`;
}

function formatFieldValue(value: unknown, env: NodeJS.ProcessEnv): string {
  const raw = Array.isArray(value) ? value.map((entry) => primitiveToString(entry)).join(",") : primitiveToString(value);
  const sanitized = truncate(sanitizeForLog(raw, env), DEFAULT_FIELD_MAX_LENGTH);
  if (/^[A-Za-z0-9_./:@=-]+$/.test(sanitized)) return sanitized;
  return JSON.stringify(sanitized);
}

function primitiveToString(value: unknown): string {
  if (value === null) return "null";
  if (typeof value === "string") return value;
  if (typeof value === "number" || typeof value === "boolean" || typeof value === "bigint") return String(value);
  return inspect(value, { depth: 2, breakLength: Infinity, compact: true });
}

function errorMessage(error: unknown): string {
  if (error instanceof Error) return error.message;
  if (typeof error === "string") return error;
  return inspect(error, { depth: 3, breakLength: Infinity, compact: true });
}

function actionableError(message: string): string {
  const firstLine = message.split(/\r?\n/).find((line) => line.trim().length > 0)?.trim() ?? "Unknown error";
  const setupExit = /Base setup command failed with exit (\d+)/i.exec(message);
  if (setupExit) return `Base setup command failed (exit ${setupExit[1]}). Inspect the task result artifact and setup output.`;
  const extractExit = /tar extract failed with exit (\d+)/i.exec(message);
  if (extractExit) return `Sandbox upload/extract failed (exit ${extractExit[1]}). Inspect the task result artifact and Modal sandbox setup.`;
  if (/Missing --/.test(firstLine) || /requires a value/.test(firstLine) || /must be/.test(firstLine)) return `CLI configuration error: ${firstLine}`;
  if (/No SWE-bench rows selected/i.test(firstLine)) return "No SWE-bench rows were selected. Check --task-json/--instance-id/--offset/--limit.";
  if (/Refusing to overwrite existing output directory/i.test(firstLine)) return `${firstLine} Use --force or choose a fresh --out-dir.`;
  if (/timeout|timed out|AbortError/i.test(firstLine)) return `Timed out: ${firstLine}`;
  if (/fetch|network|ENOTFOUND|ECONNRESET|ECONNREFUSED|ETIMEDOUT|Hugging Face/i.test(firstLine)) return `Network/fetch error: ${firstLine}`;
  if (/Modal|sandbox|snapshot/i.test(firstLine)) return `Modal/sandbox error: ${firstLine}`;
  return firstLine;
}

function panelWidth(columns: number | undefined): number {
  if (columns === undefined || columns <= 0) return DEFAULT_PANEL_WIDTH;
  return Math.max(MIN_PANEL_WIDTH, Math.min(columns, 140));
}

function panelBody(content: string, innerWidth: number, env: NodeJS.ProcessEnv): string {
  return `│ ${fit(content, innerWidth, env)} │`;
}

function fit(content: string, width: number, env: NodeJS.ProcessEnv): string {
  const sanitized = sanitizeForLog(content, env);
  if (sanitized.length === width) return sanitized;
  if (sanitized.length < width) return sanitized.padEnd(width, " ");
  return `${sanitized.slice(0, Math.max(0, width - 1))}…`;
}

function progressBar(done: number, total: number, width: number): string {
  if (total <= 0) return `[${"·".repeat(width)}]`;
  const filled = Math.max(0, Math.min(width, Math.round((done / total) * width)));
  return `[${"█".repeat(filled)}${"·".repeat(width - filled)}]`;
}

function pad2(value: number): string {
  return String(value).padStart(2, "0");
}

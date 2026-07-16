import { Writable } from "node:stream";
import { describe, expect, it } from "vitest";
import { formatDuration, formatErrorForLog, ProgressLogger, sanitizeForLog } from "./progressLogger.js";

class MemoryWritable extends Writable {
  chunks: string[] = [];
  override _write(chunk: Buffer | string, _encoding: BufferEncoding, callback: (error?: Error | null) => void): void {
    this.chunks.push(Buffer.isBuffer(chunk) ? chunk.toString("utf8") : chunk);
    callback();
  }

  output(): string {
    return this.chunks.join("");
  }
}

describe("ProgressLogger", () => {
  it("writes append-only sanitized log lines when dynamic progress is disabled", () => {
    const stream = new MemoryWritable();
    const logger = new ProgressLogger({
      title: "Test run",
      stream,
      enabled: false,
      env: { OPENAI_API_KEY: "sk-secret-value-123" },
      clock: () => new Date("2026-01-02T03:04:05.000Z"),
      nowMs: () => 0,
    });

    logger.info("starting", { token: "sk-secret-value-123", command: "API_KEY=abc123456789 python -m pytest -q" });
    logger.close();

    const output = stream.output();
    expect(output).toContain("[2026-01-02T03:04:05.000Z] INFO    starting");
    expect(output).toContain("<redacted>");
    expect(output).not.toContain("sk-secret-value-123");
    expect(output).not.toContain("abc123456789");
    expect(output).not.toContain("┌─");
  });

  it("renders and clears an in-place panel when enabled on a TTY", () => {
    const stream = new MemoryWritable() as MemoryWritable & { isTTY: boolean; columns: number };
    stream.isTTY = true;
    stream.columns = 90;
    let now = 0;
    const logger = new ProgressLogger({
      title: "Test run",
      stream,
      enabled: true,
      env: { CUSTOM_TOKEN: "secret-panel-value" },
      clock: () => new Date("2026-01-02T03:04:05.000Z"),
      nowMs: () => now,
    });

    logger.update({ taskIndex: 0, taskTotal: 2, currentTask: "django__django-1", phase: "preparing", completed: 0, failed: 0, skipped: 0 });
    logger.update({ lastEvent: "using secret-panel-value" });
    now = 65_000;
    logger.info("prepared task");
    logger.close();

    const output = stream.output();
    expect(output).toContain("\u001B[?25l");
    expect(output).toContain("\u001B[?25h");
    expect(output).toContain("┌─ Test run");
    expect(output).toContain("Task: 1/2 django__django-1");
    expect(output).toContain("prepared task");
    expect(output).not.toContain("secret-panel-value");
  });
});

describe("progress log formatting", () => {
  it("summarizes errors without stacks unless verbose is enabled", () => {
    const error = new Error("Base setup command failed with exit 2: install deps\nvery long stderr");
    error.stack = "Error: Base setup command failed\n    at secret-stack";

    expect(formatErrorForLog(error, { verbose: false })).toBe("Base setup command failed (exit 2). Inspect the task result artifact and setup output.");
    expect(formatErrorForLog(error, { verbose: true })).toContain("secret-stack");
  });

  it("redacts common secret shapes and formats durations", () => {
    expect(sanitizeForLog("Authorization=supersecret Bearer sk-live-secret-1234567890", { AUTHORIZATION: "supersecret" })).not.toContain(
      "supersecret",
    );
    expect(formatDuration(3_661_000)).toBe("1:01:01");
  });
});

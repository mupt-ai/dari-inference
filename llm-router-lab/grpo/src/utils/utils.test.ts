import { describe, expect, it } from "vitest";
import { serializeError } from "./errors.js";
import { defaultRunId } from "./ids.js";
import { runCommand } from "./process.js";
import { elapsedMs, nowIso } from "./time.js";

describe("serializeError", () => {
  it("serializes Error instances with name and optional stack", () => {
    const error = new TypeError("bad");
    const serialized = serializeError(error);
    expect(serialized.message).toBe("bad");
    expect(serialized.name).toBe("TypeError");
    expect(serialized.stack).toContain("TypeError: bad");

    const noStack = new Error("nostack");
    delete noStack.stack;
    expect(serializeError(noStack)).toEqual({ message: "nostack", name: "Error" });
  });

  it("serializes strings and JSON values", () => {
    expect(serializeError("oops")).toEqual({ message: "oops" });
    expect(serializeError({ code: 123 })).toEqual({ message: '{"code":123}' });
  });
});

describe("ids and time", () => {
  it("creates timestamped run ids", () => {
    expect(defaultRunId("prefix")).toMatch(/^prefix_\d{8}T\d{6}_[0-9a-f-]{8}$/);
  });

  it("returns ISO timestamps and elapsed milliseconds", () => {
    expect(new Date(nowIso()).toString()).not.toBe("Invalid Date");
    const start = process.hrtime.bigint() - 2_000_000n;
    expect(elapsedMs(start)).toBeGreaterThanOrEqual(1);
  });
});

describe("runCommand", () => {
  it("captures stdout, stderr, cwd, and stdin", async () => {
    const result = await runCommand(
      process.execPath,
      ["-e", "process.stdin.on('data', d => process.stdout.write(d.toString().toUpperCase())); process.stderr.write('warn')"],
      { input: "hello", cwd: process.cwd() },
    );

    expect(result.command).toContain(process.execPath);
    expect(result.cwd).toBe(process.cwd());
    expect(result.exitCode).toBe(0);
    expect(result.stdout).toBe("HELLO");
    expect(result.stderr).toBe("warn");
    expect(result.timedOut).toBe(false);
  });

  it("resolves non-zero exits when check is false", async () => {
    const result = await runCommand(process.execPath, ["-e", "process.exit(3)"], { check: false });
    expect(result.exitCode).toBe(3);
  });

  it("rejects non-zero exits by default", async () => {
    await expect(runCommand(process.execPath, ["-e", "console.error('bad'); process.exit(4)"])).rejects.toThrow("failed with exit 4");
    await expect(runCommand(process.execPath, ["-e", "console.log('stdout only'); process.exit(5)"])).rejects.toThrow("stdout only");
  });

  it("marks timed out commands", async () => {
    const result = await runCommand(process.execPath, ["-e", "setTimeout(() => {}, 1000)"], { timeoutMs: 10, check: false });
    expect(result.exitCode).not.toBe(0);
    expect(result.timedOut).toBe(true);
  });
});

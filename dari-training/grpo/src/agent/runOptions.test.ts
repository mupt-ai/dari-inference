import { describe, expect, it } from "vitest";

import { DEFAULT_SANDBOX_OPERATION_TIMEOUT_MS } from "../sandbox/defaults.js";
import { normalizeRunOptions } from "./runOptions.js";
import type { SandboxRunOptions } from "./types.js";

function options(overrides: Partial<SandboxRunOptions> = {}): SandboxRunOptions {
  return {
    task: { environment: "test", taskId: "task-1" },
    message: "fix it",
    workingDir: "/tmp/repo",
    outDir: "/tmp/out",
    sandbox: {
      workdir: "/repo",
    },
    testCommand: "true",
    maxTurns: 1,
    ...overrides,
  };
}

describe("GRPO run option normalization", () => {
  it("uses durable snapshots and the default sandbox timeout", () => {
    expect(normalizeRunOptions(options())).toMatchObject({
      sandbox: { snapshotTtlMs: null },
      sandboxOperationTimeoutMs: DEFAULT_SANDBOX_OPERATION_TIMEOUT_MS,
    });
  });

  it("preserves explicit snapshot and timeout values", () => {
    expect(
      normalizeRunOptions(
        options({
          sandbox: {
            workdir: "/repo",
            snapshotTtlMs: 0,
          },
          sandboxOperationTimeoutMs: 123,
        }),
      ),
    ).toMatchObject({
      sandbox: { snapshotTtlMs: 0 },
      sandboxOperationTimeoutMs: 123,
    });
  });
});

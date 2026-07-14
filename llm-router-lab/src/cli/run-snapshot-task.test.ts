import { resolve } from "node:path";
import { describe, expect, it } from "vitest";
import { parseCli } from "./args.js";
import { DEFAULT_SNAPSHOT_RUN_WORKDIR, snapshotTaskPlan } from "./run-snapshot-task.js";

function planFor(argv: string[]) {
  return snapshotTaskPlan(parseCli(["run-snapshot-task", ...argv]).flags);
}

describe("snapshotTaskPlan", () => {
  it("builds a base-environment plan from an image with defaults", () => {
    const plan = planFor(["--image", "python:3.11-slim", "--step", "pytest -x", "--run-id", "snapshot_run_x"]);
    expect(plan.startState).toEqual({ kind: "base_environment", image: "python:3.11-slim" });
    expect(plan.steps).toEqual([{ name: "step-1", command: "pytest -x" }]);
    expect(plan.workdir).toBe(DEFAULT_SNAPSHOT_RUN_WORKDIR);
    expect(plan.outDir).toBe(resolve("runs/snapshot_run_x"));
    expect(plan.keepSandboxOpen).toBe(false);
    expect(plan.snapshotEveryStep).toBe(true);
    expect(plan.sandboxProvider).toBe("modal");
    expect(plan.stepTimeoutMs).toBe(plan.operationTimeoutMs);
  });

  it("bounds steps by the operation timeout unless overridden", () => {
    const defaulted = planFor(["--image", "python:3.11", "--step", "true", "--operation-timeout-ms", "120000"]);
    expect(defaulted.stepTimeoutMs).toBe(120000);
    const overridden = planFor(["--image", "python:3.11", "--step", "true", "--operation-timeout-ms", "120000", "--step-timeout-ms", "5000"]);
    expect(overridden.stepTimeoutMs).toBe(5000);
  });

  it("rejects non-positive timeouts and step timeouts above the operation bound", () => {
    expect(() => planFor(["--image", "python:3.11", "--step", "true", "--step-timeout-ms", "0"])).toThrow(/--step-timeout-ms/);
    expect(() => planFor(["--image", "python:3.11", "--step", "true", "--operation-timeout-ms", "-5"])).toThrow(/--operation-timeout-ms/);
    expect(() => planFor(["--image", "python:3.11", "--step", "true", "--operation-timeout-ms", "1000", "--step-timeout-ms", "2000"])).toThrow(
      /must not exceed/,
    );
  });

  it("builds a snapshot start-state plan", () => {
    const plan = planFor(["--from-snapshot", "im-abc123", "--step", "true"]);
    expect(plan.startState).toEqual({ kind: "snapshot", snapshotId: "im-abc123" });
  });

  it("orders setup commands before task steps", () => {
    const plan = planFor([
      "--image",
      "python:3.11",
      "--setup",
      "pip install -r requirements.txt",
      "--setup",
      "pip install -e .",
      "--step",
      "pytest -x",
    ]);
    expect(plan.steps).toEqual([
      { name: "setup-1", command: "pip install -r requirements.txt" },
      { name: "setup-2", command: "pip install -e ." },
      { name: "step-1", command: "pytest -x" },
    ]);
  });

  it("does not split step commands on commas", () => {
    const plan = planFor(["--image", "python:3.11", "--step", "echo a,b && echo done"]);
    expect(plan.steps).toEqual([{ name: "step-1", command: "echo a,b && echo done" }]);
  });

  it("parses keep-open and snapshot flags", () => {
    const plan = planFor(["--image", "python:3.11", "--step", "true", "--keep-sandbox-open", "--no-step-snapshots", "--workdir", "/repo"]);
    expect(plan.keepSandboxOpen).toBe(true);
    expect(plan.snapshotEveryStep).toBe(false);
    expect(plan.workdir).toBe("/repo");
  });

  it("requires exactly one start state", () => {
    expect(() => planFor(["--step", "true"])).toThrow(/exactly one start state/);
    expect(() => planFor(["--image", "python:3.11", "--from-snapshot", "im-1", "--step", "true"])).toThrow(/exactly one start state/);
  });

  it("requires at least one step", () => {
    expect(() => planFor(["--image", "python:3.11"])).toThrow(/at least one --step/);
  });

  it("rejects unknown providers and unknown flags", () => {
    expect(() => planFor(["--image", "python:3.11", "--step", "true", "--sandbox-provider", "docker"])).toThrow(/--sandbox-provider/);
    expect(() => planFor(["--image", "python:3.11", "--step", "true", "--frobnicate"])).toThrow(/--frobnicate/);
  });
});

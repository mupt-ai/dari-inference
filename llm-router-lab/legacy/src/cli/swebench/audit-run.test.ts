import { mkdir, mkdtemp, rm, writeFile } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { afterEach, beforeEach, describe, expect, it } from "vitest";
import {
  auditSwebenchRun,
  classifyPathRow,
  detectPoisonedVerifierLog,
  isRunClean,
  strictHealthViolations,
  summarizeRunHealth,
  type AuditPathRow,
} from "./audit-run.js";

function row(overrides: Partial<AuditPathRow> & { pathId: string }): AuditPathRow {
  return { taskId: "task-1", ...overrides };
}

describe("classifyPathRow", () => {
  it("distinguishes passed, failed, missing, and trace-bad rows", () => {
    expect(classifyPathRow({ status: "completed", test: { passed: true } })).toBe("passed");
    expect(classifyPathRow({ status: "completed", test: { passed: false } })).toBe("failed");
    expect(classifyPathRow({ status: "completed", test: { exitCode: 0 } })).toBe("missing");
    expect(classifyPathRow({ status: "model_error", test: { passed: false } })).toBe("trace_bad");
    expect(classifyPathRow({ status: "max_turns" })).toBe("trace_bad");
  });
});

describe("summarizeRunHealth + strictHealthViolations", () => {
  it("passes strict health for a fully completed run with boolean labels", () => {
    const report = summarizeRunHealth({
      runDir: "/run",
      rows: [
        row({ pathId: "baseline", status: "completed", test: { passed: true, exitCode: 0 } }),
        row({ pathId: "branch-turn-001--m", status: "completed", test: { passed: false, exitCode: 1 } }),
      ],
      verifierErrors: [],
      retryProgresses: [{ file: "recheck-progress.json", pathCount: 2, checked: 2, errors: 0, complete: true }],
      poisonHits: [],
    });

    expect(report).toMatchObject({ total: 2, passed: 1, failed: 1, missing: 0, nonCompleted: 0, verifierErrorCount: 0 });
    expect(strictHealthViolations(report)).toEqual([]);
    expect(isRunClean(report)).toBe(true);
  });

  it("does not count legitimate completed official failures as infra errors or trace-bad rows", () => {
    const report = summarizeRunHealth({
      runDir: "/run",
      rows: [row({ pathId: "baseline", status: "completed", test: { passed: false, exitCode: 124 } })],
      verifierErrors: [],
      retryProgresses: [],
      poisonHits: [],
    });

    expect(report).toMatchObject({ failed: 1, traceBad: 0, verifierErrorCount: 0, nonCompleted: 0 });
    expect(report.traceRerunSelectors).toEqual([]);
    expect(strictHealthViolations(report)).toEqual([]);
  });

  it("fails strict health for unresolved verifier/recheck infra errors and builds an exact recheck retry list", () => {
    const report = summarizeRunHealth({
      runDir: "/run",
      rows: [
        // Row is still non-completed because re-verification errored out, not because the trace is bad.
        row({ pathId: "branch-turn-024--dsv4", status: "model_error", finalSnapshot: "im-1", test: { passed: false, exitCode: 0 } }),
        // A completed row whose stale error-dir entry must NOT resurface.
        row({ taskId: "task-2", pathId: "baseline", status: "completed", test: { passed: true, exitCode: 0 } }),
      ],
      verifierErrors: [
        { taskId: "task-1", pathId: "branch-turn-024--dsv4", error: "Deadline exceeded while streaming stdio for exec abc" },
        { taskId: "task-2", pathId: "baseline", error: "stale deadline error already resolved" },
      ],
      retryProgresses: [],
      poisonHits: [],
    });

    expect(report.verifierErrorCount).toBe(1);
    expect(report.recheckRetrySelectors).toEqual([{ taskId: "task-1", pathId: "branch-turn-024--dsv4" }]);
    // The infra-errored row is claimed by the recheck list, so it is excluded from trace reruns.
    expect(report.traceRerunSelectors).toEqual([]);
    const codes = strictHealthViolations(report).map((violation) => violation.code);
    expect(codes).toContain("verifier_recheck_errors_remain");
  });

  it("fails strict health for non-completed trace-bad rows and builds a fresh trace-rerun job list", () => {
    const report = summarizeRunHealth({
      runDir: "/run",
      rows: [
        row({
          pathId: "branch-turn-006--dsv4",
          status: "model_error",
          finalSnapshot: "im-old",
          pathType: "substitution",
          branchModel: { provider: "fireworks", model: "deepseek-v4-pro", thinkingLevel: "high" },
          test: { passed: false, exitCode: 0 },
        }),
      ],
      verifierErrors: [],
      retryProgresses: [],
      poisonHits: [],
    });

    expect(report.traceRerunSelectors).toEqual([
      {
        taskId: "task-1",
        pathId: "branch-turn-006--dsv4",
        previousStatus: "model_error",
        previousTest: { passed: false, exitCode: 0 },
        hasFinalSnapshot: true,
        finalSnapshot: "im-old",
        pathType: "substitution",
        branchModel: { provider: "fireworks", model: "deepseek-v4-pro", thinkingLevel: "high" },
      },
    ]);
    const codes = strictHealthViolations(report).map((violation) => violation.code);
    expect(codes).toContain("trace_bad_rows_remain");
  });

  it("never presents 0 errors as clean while nonCompleted is nonzero", () => {
    const report = summarizeRunHealth({
      runDir: "/run",
      rows: [
        row({ pathId: "baseline", status: "completed", test: { passed: true } }),
        row({ pathId: "branch-turn-001--m", status: "max_turns" }),
      ],
      verifierErrors: [],
      retryProgresses: [],
      poisonHits: [],
    });

    expect(report.verifierErrorCount).toBe(0);
    expect(report.nonCompleted).toBe(1);
    expect(isRunClean(report)).toBe(false);
  });

  it("reports retry-progress summaries without letting a stale historical error count block a clean run", () => {
    const report = summarizeRunHealth({
      runDir: "/run",
      rows: [row({ pathId: "baseline", status: "completed", test: { passed: true } })],
      verifierErrors: [],
      // The first full recheck permanently records its raw error count; later passes cleared them.
      retryProgresses: [
        { file: "recheck-progress.json", pathCount: 3300, checked: 3300, errors: 71, complete: false },
        { file: "recheck-errors-rerun-progress.json", pathCount: 71, checked: 71, errors: 0, complete: true },
      ],
      poisonHits: [],
    });

    expect(report.retryProgresses).toHaveLength(2);
    expect(isRunClean(report)).toBe(true);
  });
});

describe("detectPoisonedVerifierLog", () => {
  it("detects the Django-under-pytest poison pattern", () => {
    expect(detectPoisonedVerifierLog("/opt/miniconda3/envs/testbed/bin/python: No module named pytest\n", "django__django-10097")).toBe(
      "django_pytest_missing_module",
    );
    expect(detectPoisonedVerifierLog("tests/foo.py::TestBar::test_baz PASSED", "django__django-10097")).toBe("django_pytest_unittest_mismatch");
  });

  it("does not flag legitimate Django unittest output or pytest logs on non-Django tasks", () => {
    expect(detectPoisonedVerifierLog("test_foo (tests.M.T) ... ok\nRan 3 tests in 0.1s\nOK\n", "django__django-10097")).toBeUndefined();
    expect(detectPoisonedVerifierLog("No module named pytest", "astropy__astropy-7166")).toBeUndefined();
  });
});

describe("auditSwebenchRun (IO)", () => {
  let dir: string;

  beforeEach(async () => {
    dir = await mkdtemp(join(tmpdir(), "swebench-audit-test-"));
  });

  afterEach(async () => {
    await rm(dir, { recursive: true, force: true });
  });

  async function writePaths(taskId: string, rows: Array<Record<string, unknown>>): Promise<void> {
    const resultDir = join(dir, "tasks", taskId, "result");
    await mkdir(resultDir, { recursive: true });
    await writeFile(join(resultDir, "paths.jsonl"), rows.map((r) => JSON.stringify(r)).join("\n") + "\n", "utf8");
  }

  it("writes a health report + exact retry lists and reports non-clean with a scanned poison hit", async () => {
    await writePaths("django__django-10097", [
      { pathId: "baseline", status: "completed", test: { passed: true, exitCode: 0 } },
      { pathId: "branch-turn-006--dsv4", status: "model_error", finalSnapshot: "im-old", pathType: "substitution", branchModel: { provider: "fireworks", model: "deepseek-v4-pro", thinkingLevel: "high" }, test: { passed: false, exitCode: 0 } },
      { pathId: "branch-turn-024--dsv4", status: "model_error", finalSnapshot: "im-2", test: { passed: false, exitCode: 0 } },
    ]);

    // A poisoned Django verifier log stored in debug artifacts.
    const poisonTestDir = join(dir, "tasks", "django__django-10097", "result", "debug", "paths", "baseline", "test");
    await mkdir(poisonTestDir, { recursive: true });
    await writeFile(join(poisonTestDir, "result.json"), JSON.stringify({ passed: true, exitCode: 1, stdout: "", stderr: "No module named pytest\n" }), "utf8");

    // An unresolved verifier infra error in the recheck-errors dir for one of the model_error rows.
    const errorPathDir = join(dir, "recheck-errors", "django__django-10097", "branch-turn-024--dsv4");
    await mkdir(errorPathDir, { recursive: true });
    await writeFile(join(errorPathDir, "result.json"), JSON.stringify({ error: "Deadline exceeded while streaming stdio", exitCode: null }), "utf8");

    const { report, violations, clean } = await auditSwebenchRun({
      runDir: dir,
      scanVerifierLogs: true,
      writeRetryLists: true,
    });

    expect(clean).toBe(false);
    const codes = violations.map((violation) => violation.code);
    expect(codes).toEqual(expect.arrayContaining(["verifier_recheck_errors_remain", "trace_bad_rows_remain", "poisoned_verifier_logs"]));

    expect(report.recheckRetrySelectors).toEqual([{ taskId: "django__django-10097", pathId: "branch-turn-024--dsv4" }]);
    expect(report.traceRerunSelectors.map((selector) => selector.pathId)).toEqual(["branch-turn-006--dsv4"]);
    expect(report.poisonHits.map((hit) => hit.pattern)).toEqual(["django_pytest_missing_module"]);

    const recheckList = await import("node:fs/promises").then((fs) => fs.readFile(join(dir, "recheck-errors-retry-list.jsonl"), "utf8"));
    expect(recheckList.trim()).toBe(JSON.stringify({ taskId: "django__django-10097", pathId: "branch-turn-024--dsv4" }));

    const details = await import("node:fs/promises").then((fs) => fs.readFile(join(dir, "trace-rerun-list.details.jsonl"), "utf8"));
    expect(JSON.parse(details.trim())).toMatchObject({ taskId: "django__django-10097", pathId: "branch-turn-006--dsv4", previousStatus: "model_error", hasFinalSnapshot: true, finalSnapshot: "im-old" });
  });

  it("reports a fully completed run as clean", async () => {
    await writePaths("astropy__astropy-7166", [
      { pathId: "baseline", status: "completed", test: { passed: false, exitCode: 124 } },
      { pathId: "branch-turn-001--m", status: "completed", test: { passed: true, exitCode: 0 } },
    ]);

    const { clean, violations, report } = await auditSwebenchRun({ runDir: dir, scanVerifierLogs: true });
    expect(clean).toBe(true);
    expect(violations).toEqual([]);
    expect(report).toMatchObject({ total: 2, passed: 1, failed: 1, nonCompleted: 0 });
  });
});

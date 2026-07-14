import { afterEach, describe, expect, it, vi } from "vitest";
import { buildOfficialSwebenchTestSpec, parseOfficialSwebenchEvalResult, swebenchHarnessCommand } from "./swebench_harness.js";

afterEach(() => {
  vi.unstubAllEnvs();
});

describe("official SWE-bench harness bridge", () => {
  it("runs the official harness package through uv by default", async () => {
    let capturedInput = "";
    const spec = await buildOfficialSwebenchTestSpec(
      {
        instance_id: "django__django-10880",
        repo: "django/django",
        version: "3.0",
        base_commit: "abc",
        test_patch: "diff --git a/tests/aggregation/tests.py b/tests/aggregation/tests.py\n",
      },
      {
        runner: async (command, args, options) => {
          capturedInput = options?.input ?? "";
          expect(command).toBe("uv");
          expect(args.slice(0, 4)).toEqual(["run", "--with", "swebench==4.1.0", "python"]);
          expect(args[4]?.endsWith("swebench_harness_bridge.py")).toBe(true);
          expect(args[5]).toBe("test-spec");
          expect(args).not.toContain("-c");
          return {
            command: [command, ...args].join(" "),
            exitCode: 0,
            stdout: JSON.stringify({
              schemaVersion: 1,
              kind: "official_swebench_test_spec",
              instanceId: "django__django-10880",
              repo: "django/django",
              version: "3.0",
              evalScript: "#!/bin/bash\n./tests/runtests.py --verbosity 2 --settings=test_sqlite --parallel 1 aggregation.tests",
              evalScriptList: ["./tests/runtests.py --verbosity 2 --settings=test_sqlite --parallel 1 aggregation.tests"],
              testDirectives: ["aggregation.tests"],
              failToPass: ["test_count_distinct_expression (aggregation.tests.AggregateTestCase)"],
              passToPass: [],
            }),
            stderr: "",
            timedOut: false,
          };
        },
      },
    );

    expect(JSON.parse(capturedInput)).toMatchObject({ instance_id: "django__django-10880", repo: "django/django" });
    expect(spec.evalScript).toContain("./tests/runtests.py");
    expect(spec.evalScript).not.toContain("python -m pytest");
    expect(spec.testDirectives).toEqual(["aggregation.tests"]);
  });

  it("parses official eval output instead of trusting shell exit codes", async () => {
    let capturedInput = "";
    const result = await parseOfficialSwebenchEvalResult(
      {
        row: { instance_id: "django__django-10880", repo: "django/django", version: "3.0" },
        stdout: "setup output",
        stderr: ">>>>> Start Test Output\nFAILED (failures=1)\n>>>>> End Test Output\ncleanup succeeded",
      },
      {
        runner: async (command, args, options) => {
          capturedInput = options?.input ?? "";
          expect(command).toBe("uv");
          expect(args).toContain("swebench==4.1.0");
          expect(args[4]?.endsWith("swebench_harness_bridge.py")).toBe(true);
          expect(args[5]).toBe("eval-result");
          expect(args).not.toContain("-c");
          return {
            command: [command, ...args].join(" "),
            exitCode: 0,
            stdout: JSON.stringify({
              schemaVersion: 1,
              kind: "official_swebench_eval_result",
              found: true,
              resolved: false,
              resolution: "RESOLVED_NO",
              badCodes: [],
              statusMapCount: 1,
              report: { FAIL_TO_PASS: { failure: ["test"] } },
            }),
            stderr: "",
            timedOut: false,
          };
        },
      },
    );

    expect(JSON.parse(capturedInput)).toMatchObject({ row: { instance_id: "django__django-10880" }, stdout: "setup output" });
    expect(result).toMatchObject({ found: true, resolved: false, resolution: "RESOLVED_NO", statusMapCount: 1 });
  });

  it("allows a caller-provided Python executable instead of uv", () => {
    vi.stubEnv("SWEBENCH_HARNESS_PYTHON", "/opt/swebench/bin/python");

    const command = swebenchHarnessCommand();

    expect(command.command).toBe("/opt/swebench/bin/python");
    expect(command.args[0]?.endsWith("swebench_harness_bridge.py")).toBe(true);
    expect(command.args[1]).toBe("test-spec");
  });
});

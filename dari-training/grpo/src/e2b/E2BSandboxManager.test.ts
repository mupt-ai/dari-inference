import { CommandExitError } from "e2b";
import { describe, expect, it } from "vitest";

import {
  E2BSandboxHandle,
  isMissingSnapshot,
  isRetryableE2BFailure,
  isSandboxLimit,
  templateName,
} from "./E2BSandboxManager.js";

function fakeSandbox(run: (command: string, options: Record<string, unknown>) => Promise<unknown>) {
  const calls: Array<{ command: string; options: Record<string, unknown> }> = [];
  const sandbox = {
    sandboxId: "sbx-1",
    commands: {
      run: async (command: string, options: Record<string, unknown>) => {
        calls.push({ command, options });
        return await run(command, options);
      },
    },
    files: {
      getInfo: async (path: string) => ({ type: path.endsWith("/") ? "dir" : "file" }),
      list: async () => [{ name: "src", type: "dir" }, { name: "a.py", type: "file" }],
    },
  };
  return { handle: new E2BSandboxHandle(sandbox as never), calls };
}

describe("E2BSandboxHandle", () => {
  it("runs argv as one quoted shell command with the caller's cwd, env, and no E2B timeout", async () => {
    const { handle, calls } = fakeSandbox(async () => ({ stdout: "out", stderr: "", exitCode: 0 }));
    const process = await handle.exec(["bash", "-lc", "echo 'hi' && ls"], {
      workdir: "/testbed",
      env: { A: "1" },
    });

    expect(await process.wait()).toBe(0);
    expect(await process.stdout.readText()).toBe("out");
    expect(calls[0]).toEqual({
      command: "bash -lc 'echo '\\''hi'\\'' && ls'",
      options: { cwd: "/testbed", envs: { A: "1" }, timeoutMs: 0 },
    });
  });

  it("reports a nonzero exit as an exit code, not an exception", async () => {
    const { handle } = fakeSandbox(async () => {
      throw new CommandExitError({ exitCode: 3, stdout: "partial", stderr: "boom", error: "exit status 3" } as never);
    });
    const process = await handle.exec(["false"]);

    expect(await process.wait()).toBe(3);
    expect(await process.stderr.readText()).toBe("boom");
  });

  it("maps E2B file types to the runtime's directory/file names", async () => {
    const { handle } = fakeSandbox(async () => ({}));

    expect(await handle.filesystem.stat("/testbed/")).toEqual({ type: "directory" });
    expect(await handle.filesystem.listFiles("/testbed")).toEqual([
      { name: "src", type: "directory" },
      { name: "a.py", type: "file" },
    ]);
  });
});

describe("E2B helpers", () => {
  it("names templates by image and workdir", () => {
    expect(templateName("swebench/a:latest", "/testbed")).toBe(templateName("swebench/a:latest", "/testbed"));
    expect(templateName("swebench/a:latest", "/testbed")).not.toBe(templateName("swebench/b:latest", "/testbed"));
    expect(templateName("swebench/a:latest", "/testbed")).toMatch(/^dari-grpo-[0-9a-f]{20}$/);
  });

  it("treats only a 404 as a missing snapshot", () => {
    expect(isMissingSnapshot(new Error("404: template 'abc' not found"))).toBe(true);
    expect(isMissingSnapshot(new Error("Rate limit exceeded: maximum number of concurrent E2B sandboxes (20)"))).toBe(false);
    expect(isMissingSnapshot(new Error("E2B snapshot check timed out"))).toBe(false);
  });

  it("recognizes the team's concurrent sandbox cap", () => {
    expect(isSandboxLimit(new Error(
      "Rate limit exceeded, please try again later - you have reached the maximum number of concurrent E2B sandboxes (20).",
    ))).toBe(true);
    expect(isSandboxLimit(new Error("503 Service Unavailable"))).toBe(false);
  });

  it("retries only transient failures", () => {
    expect(isRetryableE2BFailure(new Error("503 Service Unavailable"))).toBe(true);
    expect(isRetryableE2BFailure(new SyntaxError("Unexpected end of JSON input"))).toBe(true);
    expect(isRetryableE2BFailure(new Error("template not found"))).toBe(false);
    // A timed-out create may have succeeded server side; retrying would leak it.
    expect(isRetryableE2BFailure(new Error("503: request timeout"))).toBe(false);
  });
});

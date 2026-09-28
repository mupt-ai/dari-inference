import { afterEach, describe, expect, it, vi } from "vitest";
import { createSandboxTools, getSandboxToolSpecs } from "./tools.js";

interface FakeEntry {
  type: "file" | "directory";
  name: string;
}

function textOf(result: { content: Array<{ type: string; text?: string }> }): string {
  return result.content[0]?.text ?? "";
}

async function runTool(tool: any, params: unknown) {
  const prepared = tool.prepareArguments?.(structuredClone(params)) ?? params;
  return tool.execute("id", prepared);
}

function fakeSandbox(initialFiles: Record<string, string> = {}, initialDirs: string[] = []) {
  const files = new Map(Object.entries(initialFiles));
  const dirs = new Set(["/", "/repo", ...initialDirs]);
  const executed: Array<{ command: string[]; params: unknown }> = [];
  return {
    files,
    dirs,
    executed,
    filesystem: {
      async stat(path: string) {
        if (dirs.has(path)) return { type: "directory" };
        if (files.has(path)) return { type: "file" };
        throw new Error(`missing ${path}`);
      },
      async listFiles(path: string): Promise<FakeEntry[]> {
        const prefix = path.endsWith("/") ? path : `${path}/`;
        const names = new Map<string, FakeEntry>();
        for (const dir of dirs) {
          if (dir.startsWith(prefix)) {
            const rest = dir.slice(prefix.length);
            if (rest && !rest.includes("/")) names.set(rest, { type: "directory", name: rest });
          }
        }
        for (const file of files.keys()) {
          if (file.startsWith(prefix)) {
            const rest = file.slice(prefix.length);
            if (rest && !rest.includes("/")) names.set(rest, { type: "file", name: rest });
          }
        }
        return [...names.values()].sort((a, b) => a.name.localeCompare(b.name));
      },
      async readBytes(path: string): Promise<Uint8Array> {
        const value = files.get(path);
        if (value === undefined) throw new Error(`missing ${path}`);
        return Buffer.from(value, "utf8");
      },
      async writeText(content: string, path: string): Promise<void> {
        files.set(path, content);
      },
      async makeDirectory(path: string): Promise<void> {
        let current = "";
        for (const part of path.split("/").filter(Boolean)) {
          current += `/${part}`;
          dirs.add(current);
        }
      },
    },
    async exec(command: string[], params: { workdir?: string; env?: Record<string, string> }) {
      executed.push({ command, params });
      const script = command.join(" ");
      const stdout = script.includes("no-output")
        ? ""
        : script.includes("big-output")
          ? "x".repeat(60 * 1024)
          : script.includes("utf8-output")
            ? "🙂".repeat(20_000)
            : script.includes("many-lines")
              ? Array.from({ length: 2105 }, (_, index) => `line-${index + 1}`).join("\n")
              : `out:${script}:${params.workdir}:${params.env?.HELLO ?? ""}`;
      const stderr = script.includes("no-output") || script.includes("stdout-only") || script.includes("big-output") ? "" : "err";
      return {
        stdout: { readText: async () => stdout },
        stderr: { readText: async () => stderr },
        wait: async () => (script.includes("fail") ? 2 : 0),
      };
    },
  };
}

afterEach(() => {
  vi.useRealTimers();
});

describe("Sandbox tool specs", () => {
  it("exports Pi-compatible router-visible tool schemas", () => {
    const specs = getSandboxToolSpecs();
    expect(specs.map((tool) => tool.name)).toEqual(["read", "write", "edit", "bash"]);
    expect(specs.map((tool) => tool.description)).toEqual([
      "Read the contents of a file. Supports text files and images (jpg, png, gif, webp). Images are sent as attachments. For text files, output is truncated to 2000 lines or 50KB (whichever is hit first). Use offset/limit for large files. When you need the full file, continue with offset until complete.",
      "Write content to a file. Creates the file if it doesn't exist, overwrites if it does. Automatically creates parent directories.",
      "Edit a single file using exact text replacement. Every edits[].oldText must match a unique, non-overlapping region of the original file. If two changes affect the same block or nearby lines, merge them into one edit instead of emitting overlapping edits. Do not include large unchanged regions just to connect distant changes.",
      "Execute a bash command in the current working directory. Returns stdout and stderr. Output is truncated to last 2000 lines or 50KB (whichever is hit first). If truncated, full output is saved to a temp file. Optionally provide a timeout in seconds.",
    ]);
    expect(specs[0]?.parametersSchema).toMatchObject({
      type: "object",
      properties: { path: { description: "Path to the file to read (relative or absolute)" } },
    });
    expect(specs[2]?.parametersSchema).toMatchObject({ properties: { edits: { type: "array" } } });
    expect(specs[3]?.parametersSchema).toMatchObject({ properties: { command: { description: "Bash command to execute" }, timeout: { type: "number" } } });
  });
});

describe("Sandbox tools", () => {
  it("reads directories, files, and images through sandbox filesystem operations", async () => {
    const sandbox = fakeSandbox(
      {
        "/repo/a.txt": "one\ntwo\nthree\nfour",
        "/repo/sub/file.txt": "nested",
      },
      ["/repo/sub"],
    );
    const tools = createSandboxTools({ sandbox: sandbox as any, workdir: "/repo" });
    const read = tools.find((tool) => tool.name === "read")!;

    expect(textOf(await runTool(read, { path: "." }))).toBe("file\ta.txt\ndirectory\tsub");
    expect(textOf(await runTool(read, { path: "a.txt", offset: 2, limit: 2 }))).toContain("two\nthree");
    expect(textOf(await runTool(read, { path: "a.txt", offset: 2, limit: 2 }))).toContain("Use offset=4 to continue");

    sandbox.files.set("/repo/huge.txt", "z".repeat(60 * 1024));
    expect(textOf(await runTool(read, { path: "huge.txt" }))).toContain("exceeds 50.0KB limit");

    sandbox.files.set("/repo/image.png", "fake-png");
    const image = await runTool(read, { path: "image.png" });
    expect(textOf(image)).toBe("Read image file [image/png]");
    expect(image.content[1]).toMatchObject({ type: "image", mimeType: "image/png", data: Buffer.from("fake-png").toString("base64") });
  });

  it("writes files, creates parents, and applies single and multi edits", async () => {
    const sandbox = fakeSandbox({ "/repo/existing.txt": "alpha beta gamma" });
    const tools = createSandboxTools({ sandbox: sandbox as any, workdir: "/repo" });
    const write = tools.find((tool) => tool.name === "write")!;
    const edit = tools.find((tool) => tool.name === "edit")!;

    expect(textOf(await runTool(write, { path: "nested/new.txt", content: "hello" }))).toContain("Successfully wrote 5 bytes");
    expect(sandbox.files.get("/repo/nested/new.txt")).toBe("hello");
    expect(sandbox.dirs.has("/repo/nested")).toBe(true);

    await runTool(edit, { path: "existing.txt", oldText: "beta", newText: "BETA" });
    expect(sandbox.files.get("/repo/existing.txt")).toBe("alpha BETA gamma");

    await runTool(edit, {
      path: "existing.txt",
      edits: [
        { oldText: "alpha", newText: "A" },
        { oldText: "gamma", newText: "G" },
      ],
    });
    expect(sandbox.files.get("/repo/existing.txt")).toBe("A BETA G");
  });

  it("runs bash commands in the sandbox workdir with Pi bash semantics", async () => {
    const sandbox = fakeSandbox();
    const [read, _write, _edit, bash] = createSandboxTools({ sandbox: sandbox as any, workdir: "/repo", defaultTimeoutMs: 123 });

    const result = await runTool(bash, { command: "echo ok" });
    expect(textOf(result)).toContain("out:bash -lc echo ok:/repo:");
    expect(textOf(result)).toContain("err");
    expect(sandbox.executed[0]?.params).toMatchObject({ timeoutMs: 123, workdir: "/repo" });

    await runTool(bash, { command: "echo seconds", timeout: 2 });
    expect(sandbox.executed.at(-1)?.params).toMatchObject({ timeoutMs: 2000 });

    await runTool(bash, { command: "echo zero", timeout: 0 });
    expect(sandbox.executed.at(-1)?.params).toMatchObject({ timeoutMs: 0 });

    await expect(runTool(bash, { command: "fail" })).rejects.toThrow("Command exited with code 2");
    expect(textOf(await runTool(bash, { command: "no-output" }))).toContain("(no output)");

    const bigOutput = await runTool(bash, { command: "big-output" });
    expect(textOf(bigOutput)).toContain("Full output: /repo/.dari-training/bash-output-");
    expect(bigOutput.details).toMatchObject({ fullOutputPath: expect.stringMatching(/^\/repo\/\.dari-training\/bash-output-/), truncation: { truncatedBy: "bytes" } });
    expect(textOf(await runTool(read, { path: (bigOutput.details as any).fullOutputPath }))).toContain("exceeds 50.0KB limit");
    expect(sandbox.files.get((bigOutput.details as any).fullOutputPath)).toContain("x".repeat(60));

    const manyLines = await runTool(bash, { command: "many-lines" });
    expect(textOf(manyLines)).toContain("Showing lines");
    expect(manyLines.details).toMatchObject({ truncation: { truncatedBy: "lines" } });

    const utf8Output = await runTool(bash, { command: "utf8-output" });
    expect((utf8Output.details as any).truncation.outputBytes).toBeLessThanOrEqual(50 * 1024);
    expect(textOf(utf8Output)).toContain("🙂");

    const writeText = sandbox.filesystem.writeText;
    sandbox.filesystem.writeText = async (content: string, path: string) => {
      if (path.includes("/.dari-training/")) throw new Error("copy unavailable");
      return writeText(content, path);
    };
    expect(textOf(await runTool(bash, { command: "big-output" }))).toContain("Full output:");
    await expect(runTool(bash, { command: "big-output fail" })).rejects.toThrow("Command exited with code 2");
  });

  it("caps bash tool execution with the sandbox operation timeout", async () => {
    vi.useFakeTimers();
    const sandbox = fakeSandbox();
    (sandbox as any).exec = vi.fn(async (command: string[], params: { workdir?: string; timeoutMs?: number }) => {
      sandbox.executed.push({ command, params });
      return {
        stdout: { readText: async () => await new Promise<string>(() => undefined) },
        stderr: { readText: async () => "" },
        wait: async () => 0,
      };
    });
    const bash = createSandboxTools({ sandbox: sandbox as any, workdir: "/repo", operationTimeoutMs: 5 })[3]!;

    const run = runTool(bash, { command: "sleep forever", timeout: 20 });
    const rejection = expect(run).rejects.toMatchObject({ name: "TimeoutError", timeoutMs: 5 });
    await vi.advanceTimersByTimeAsync(5);

    await rejection;
    expect(sandbox.executed[0]?.params).toMatchObject({ timeoutMs: 20_000 });
  });

  it("acts as the agent user: commands run as it and written files become its own", async () => {
    const sandbox = fakeSandbox();
    const tools = createSandboxTools({ sandbox: sandbox as any, workdir: "/repo", user: "agent" });
    await runTool(tools.find((tool) => tool.name === "bash")!, { command: "whoami" });
    await runTool(tools.find((tool) => tool.name === "write")!, { path: "sub/new.txt", content: "x" });

    expect(sandbox.executed[0]?.command).toEqual(["runuser", "-u", "agent", "--", "bash", "-lc", "whoami"]);
    const chowns = sandbox.executed.slice(1).map((entry) => entry.command.slice(3));
    // The file and the directory created for it, up to the workdir.
    expect(chowns).toContainEqual(["chown", "/repo/sub/new.txt", "/repo", "agent"]);
    expect(chowns).toContainEqual(["chown", "/repo/sub", "/repo", "agent"]);
  });

  it("supports root workdirs but rejects escapes from non-root workdirs", async () => {
    const rootSandbox = fakeSandbox({ "/outside.txt": "ok" }, []);
    const rootRead = createSandboxTools({ sandbox: rootSandbox as any, workdir: "/" })[0]!;
    expect(textOf(await runTool(rootRead, { path: "/outside.txt" }))).toBe("ok");

    const sandbox = fakeSandbox({ "/repo/a.txt": "ok", "/repo/overlap.txt": "abcd" });
    const [read, write, edit] = createSandboxTools({ sandbox: sandbox as any, workdir: "/repo" });
    await expect(runTool(read!, { path: "../secret" })).rejects.toThrow("Path escapes sandbox workdir");
    await expect(runTool(write!, { path: "/tmp/secret", content: "x" })).rejects.toThrow("Path escapes sandbox workdir");
    await expect(runTool(edit!, { path: "/tmp/secret", oldText: "x", newText: "y" })).rejects.toThrow("Path escapes sandbox workdir");
  });

  it("reports invalid edits using Pi edit validation", async () => {
    const sandbox = fakeSandbox({
      "/repo/dupe.txt": "x x",
      "/repo/overlap.txt": "abcd",
    });
    const edit = createSandboxTools({ sandbox: sandbox as any, workdir: "/repo" })[2]!;

    await expect(runTool(edit, { path: "dupe.txt", oldText: "x", newText: "y" })).rejects.toThrow("must be unique");
    await expect(runTool(edit, { path: "overlap.txt", oldText: "missing", newText: "y" })).rejects.toThrow("Could not find");
    await expect(runTool(edit, { path: "overlap.txt", oldText: "", newText: "y" })).rejects.toThrow("oldText must not be empty");
    await expect(
      runTool(edit, {
        path: "overlap.txt",
        edits: [
          { oldText: "abc", newText: "x" },
          { oldText: "bc", newText: "y" },
        ],
      }),
    ).rejects.toThrow("overlap");
  });
});

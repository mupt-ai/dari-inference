import { mkdtemp, writeFile, rm, mkdir, realpath, symlink } from "node:fs/promises";
import { join } from "node:path";
import { tmpdir } from "node:os";
import { afterEach, beforeEach, describe, expect, it } from "vitest";
import { loadTaskBundle, parseTaskBundleManifest, TASK_BUNDLE_TEST_COMMAND, TASK_BUNDLE_VERIFY_REMOTE_PATH } from "./bundle.js";

let dir: string;

beforeEach(async () => {
  dir = await mkdtemp(join(tmpdir(), "llm-router-task-bundle-test-"));
});

afterEach(async () => {
  await rm(dir, { recursive: true, force: true });
});

describe("task bundle manifests", () => {
  it("loads a minimal executable bundle and resolves paths relative to the manifest", async () => {
    await mkdir(join(dir, "repo"));
    await writeFile(join(dir, "prompt.md"), "fix the bug", "utf8");
    await writeFile(join(dir, "verify.sh"), "#!/bin/bash\npytest tests/test_bug.py::test_bug\n", "utf8");
    const manifestPath = join(dir, "task-bundle.json");
    await writeFile(
      manifestPath,
      JSON.stringify({
        schemaVersion: 1,
        id: "django__django-1",
        repoDir: "repo",
        promptFile: "prompt.md",
        verifyFile: "verify.sh",
        runtime: { image: "python:3.11", workdir: "/testbed" },
      }),
      "utf8",
    );

    const bundle = await loadTaskBundle(manifestPath);

    expect(bundle).toMatchObject({
      rootDir: dir,
      id: "django__django-1",
      task: { environment: "task_bundle", taskId: "django__django-1" },
      repoDir: await realpath(join(dir, "repo")),
      promptFile: await realpath(join(dir, "prompt.md")),
      prompt: "fix the bug",
      verifyFile: await realpath(join(dir, "verify.sh")),
      verifyScript: "#!/bin/bash\npytest tests/test_bug.py::test_bug\n",
      runtime: { image: "python:3.11", workdir: "/testbed" },
      testCommand: TASK_BUNDLE_TEST_COMMAND,
      testFiles: [{ path: TASK_BUNDLE_VERIFY_REMOTE_PATH, content: "#!/bin/bash\npytest tests/test_bug.py::test_bug\n" }],
    });
  });

  it("rejects bundles that would upload judge-only files with the repo", async () => {
    await mkdir(join(dir, "repo"));
    await writeFile(join(dir, "repo", "prompt.md"), "fix", "utf8");
    await writeFile(join(dir, "verify.sh"), "pytest\n", "utf8");

    const rootRepoManifest = join(dir, "root-repo.json");
    await writeFile(
      rootRepoManifest,
      JSON.stringify({
        id: "id",
        repoDir: ".",
        promptFile: "repo/prompt.md",
        verifyFile: "verify.sh",
        runtime: { image: "python:3.11", workdir: "/testbed" },
      }),
      "utf8",
    );
    await expect(loadTaskBundle(rootRepoManifest)).rejects.toThrow("manifest must be outside repoDir");

    const promptInRepoManifest = join(dir, "prompt-in-repo.json");
    await writeFile(
      promptInRepoManifest,
      JSON.stringify({
        id: "id",
        repoDir: "repo",
        promptFile: "repo/prompt.md",
        verifyFile: "verify.sh",
        runtime: { image: "python:3.11", workdir: "/testbed" },
      }),
      "utf8",
    );
    await expect(loadTaskBundle(promptInRepoManifest)).rejects.toThrow("promptFile must be outside repoDir");

    await writeFile(join(dir, "prompt.md"), "fix", "utf8");
    const verifyInRepoManifest = join(dir, "verify-in-repo.json");
    await writeFile(join(dir, "repo", "verify.sh"), "pytest\n", "utf8");
    await writeFile(
      verifyInRepoManifest,
      JSON.stringify({
        id: "id",
        repoDir: "repo",
        promptFile: "prompt.md",
        verifyFile: "repo/verify.sh",
        runtime: { image: "python:3.11", workdir: "/testbed" },
      }),
      "utf8",
    );
    await expect(loadTaskBundle(verifyInRepoManifest)).rejects.toThrow("verifyFile must be outside repoDir");
  });

  it("resolves symlinks before checking bundle boundaries", async () => {
    await mkdir(join(dir, "repo"));
    await writeFile(join(dir, "prompt.md"), "fix", "utf8");
    await writeFile(join(dir, "verify.sh"), "pytest\n", "utf8");
    await symlink(dir, join(dir, "repo", "bundle-root-link"));
    const manifestPath = join(dir, "repo", "bundle-root-link", "task-bundle.json");
    await writeFile(
      join(dir, "task-bundle.json"),
      JSON.stringify({
        id: "id",
        repoDir: "repo/bundle-root-link",
        promptFile: "prompt.md",
        verifyFile: "verify.sh",
        runtime: { image: "python:3.11", workdir: "/testbed" },
      }),
      "utf8",
    );

    await expect(loadTaskBundle(manifestPath)).rejects.toThrow("manifest must be outside repoDir");
  });

  it("rejects absolute bundle paths", async () => {
    await mkdir(join(dir, "repo"));
    await writeFile(join(dir, "prompt.md"), "fix", "utf8");
    await writeFile(join(dir, "verify.sh"), "pytest\n", "utf8");

    for (const [field, value] of [
      ["repoDir", join(dir, "repo")],
      ["promptFile", join(dir, "prompt.md")],
      ["verifyFile", join(dir, "verify.sh")],
    ] as const) {
      const manifestPath = join(dir, `absolute-${field}.json`);
      await writeFile(
        manifestPath,
        JSON.stringify({
          id: "id",
          repoDir: "repo",
          promptFile: "prompt.md",
          verifyFile: "verify.sh",
          [field]: value,
          runtime: { image: "python:3.11", workdir: "/testbed" },
        }),
        "utf8",
      );

      await expect(loadTaskBundle(manifestPath)).rejects.toThrow(`${field} must be relative`);
    }
  });

  it("rejects paths that escape the bundle directory", async () => {
    const outsideDir = await mkdtemp(join(tmpdir(), "llm-router-task-bundle-outside-"));
    try {
      await mkdir(join(dir, "repo"));
      await mkdir(join(outsideDir, "repo"));
      await writeFile(join(dir, "prompt.md"), "fix", "utf8");
      await writeFile(join(dir, "verify.sh"), "pytest\n", "utf8");
      await writeFile(join(outsideDir, "prompt.md"), "outside", "utf8");
      await writeFile(join(outsideDir, "verify.sh"), "outside\n", "utf8");

      for (const [name, overrides] of [
        ["outside-repo", { repoDir: "../repo" }],
        ["outside-prompt", { promptFile: "../prompt.md" }],
        ["outside-verify", { verifyFile: "../verify.sh" }],
      ] as const) {
        const nestedDir = join(outsideDir, "bundle");
        await mkdir(join(nestedDir, "repo"), { recursive: true });
        await writeFile(join(nestedDir, "prompt.md"), "fix", "utf8");
        await writeFile(join(nestedDir, "verify.sh"), "pytest\n", "utf8");
        const manifestPath = join(nestedDir, `${name}.json`);
        const manifest = {
          id: "id",
          repoDir: "repo",
          promptFile: "prompt.md",
          verifyFile: "verify.sh",
          runtime: { image: "python:3.11", workdir: "/testbed" },
        };
        Object.assign(manifest, overrides);
        await writeFile(manifestPath, JSON.stringify(manifest), "utf8");
        await expect(loadTaskBundle(manifestPath)).rejects.toThrow("must resolve inside the bundle directory");
      }

      await symlink(join(outsideDir, "prompt.md"), join(dir, "prompt-link.md"));
      const symlinkManifest = join(dir, "symlink-outside.json");
      await writeFile(
        symlinkManifest,
        JSON.stringify({
          id: "id",
          repoDir: "repo",
          promptFile: "prompt-link.md",
          verifyFile: "verify.sh",
          runtime: { image: "python:3.11", workdir: "/testbed" },
        }),
        "utf8",
      );
      await expect(loadTaskBundle(symlinkManifest)).rejects.toThrow("promptFile must resolve inside the bundle directory");
    } finally {
      await rm(outsideDir, { recursive: true, force: true });
    }
  });

  it("rejects malformed manifests", () => {
    expect(() => parseTaskBundleManifest("not json")).toThrow("valid JSON");
    expect(() => parseTaskBundleManifest(JSON.stringify({ repoDir: "repo", promptFile: "prompt.md", verifyFile: "verify.sh" }))).toThrow("id");
    expect(() =>
      parseTaskBundleManifest(
        JSON.stringify({
          id: "id",
          repoDir: "repo",
          promptFile: "prompt.md",
          verifyFile: "verify.sh",
          setupCommands: [],
          runtime: { image: "python:3.11", workdir: "/testbed" },
        }),
      ),
    ).toThrow("unsupported field");
    expect(() =>
      parseTaskBundleManifest(
        JSON.stringify({
          id: "id",
          repoDir: "repo",
          promptFile: "prompt.md",
          verifyFile: "verify.sh",
          runtime: { image: "python:3.11", workdir: "/testbed", modal: {} },
        }),
      ),
    ).toThrow("unsupported field");
    expect(() =>
      parseTaskBundleManifest(
        JSON.stringify({
          id: "id",
          repoDir: "repo",
          promptFile: "prompt.md",
          verifyFile: "verify.sh",
          runtime: { image: "", workdir: "/testbed" },
        }),
      ),
    ).toThrow("runtime.image");
    expect(() =>
      parseTaskBundleManifest(
        JSON.stringify({
          id: "id",
          repoDir: "repo",
          promptFile: "prompt.md",
          verifyFile: "verify.sh",
          runtime: { image: "python:3.11" },
        }),
      ),
    ).toThrow("runtime.workdir");
    expect(() =>
      parseTaskBundleManifest(
        JSON.stringify({
          id: "id",
          repoDir: "repo",
          promptFile: "prompt.md",
          verifyFile: "verify.sh",
          runtime: { image: "python:3.11", workdir: "testbed" },
        }),
      ),
    ).toThrow("absolute sandbox path");
  });
});

import { mkdtemp, mkdir, readFile, rm, writeFile } from "node:fs/promises";
import { tmpdir } from "node:os";
import { dirname, join } from "node:path";
import { afterEach, beforeEach, describe, expect, it } from "vitest";

import { e2bDockerfile } from "./harbor_image.js";
import { harborRow, isHarborRow } from "./harbor_rows.js";
import { readHarborTaskSpec, substituteEnv } from "./harbor_spec.js";
import { localHarborRows, selectHarborTasks } from "./harbor_tasks.js";
import { parseHarborReward } from "./harbor_verify.js";

async function writeFiles(root: string, files: Record<string, string>): Promise<void> {
  for (const [path, content] of Object.entries(files)) {
    await mkdir(dirname(join(root, path)), { recursive: true });
    await writeFile(join(root, path), content);
  }
}

let dir: string;

beforeEach(async () => {
  dir = await mkdtemp(join(tmpdir(), "harbor-"));
});

afterEach(async () => {
  await rm(dir, { recursive: true, force: true });
});

describe("harbor rows", () => {
  it("names the task after its directory and pins the revision", () => {
    const row = harborRow("FineEnvs/terminal", "abc123", "tasks/candidate-0036");
    expect(isHarborRow(row)).toBe(true);
    expect(row).toMatchObject({ instance_id: "candidate-0036", _harbor_task_dir: "tasks/candidate-0036" });
    expect(isHarborRow({ instance_id: "django__django-1" })).toBe(false);
    expect(() => harborRow("d", "", "t")).toThrow();
  });
});

describe("selectHarborTasks", () => {
  const available = ["a", "b", "c", "d", "e"];

  it("takes the named tasks, a seeded sample, or everything", () => {
    expect(selectHarborTasks(available, { tasks: ["c", "a"], seed: 1 }, "src")).toEqual(["c", "a"]);
    expect(selectHarborTasks(available, { seed: 1 }, "src")).toEqual(available);
    const sample = selectHarborTasks(available, { count: 3, seed: 7 }, "src");
    expect(sample).toHaveLength(3);
    expect(new Set(sample).size).toBe(3);
    // Same seed, same sample, whatever order the source listed them in.
    expect(selectHarborTasks([...available].reverse(), { count: 3, seed: 7 }, "src")).toEqual(sample);
  });

  it("rejects unknown tasks and oversized samples", () => {
    expect(() => selectHarborTasks(available, { tasks: ["z"], seed: 1 }, "src")).toThrow("no tasks z");
    expect(() => selectHarborTasks(available, { count: 6, seed: 1 }, "src")).toThrow("fewer than count 6");
    expect(() => selectHarborTasks([], { seed: 1 }, "src")).toThrow("no Harbor task directories");
  });
});

describe("localHarborRows", () => {
  it("copies every file of the selected tasks into the run, except solutions", async () => {
    const source = join(dir, "source");
    const outDir = join(dir, "run");
    for (const task of ["task-b", "task-a"]) {
      await writeFiles(join(source, task), {
        "task.toml": "",
        "instruction.md": `${task} instruction`,
        "environment/Dockerfile": "FROM ubuntu",
        "tests/test.sh": "exit 0",
        "tests/fixtures/data.json": "{}",
        "solution/solve.sh": "answer",
      });
    }
    await mkdir(join(source, ".cache"));

    expect((await localHarborRows(source, { seed: 1 }, outDir)).map((row) => row.instance_id))
      .toEqual(["task-a", "task-b"]);
    expect(await localHarborRows(source, { tasks: ["task-b"], seed: 1 }, outDir)).toEqual([
      { instance_id: "task-b", _task_source: "harbor", _harbor_local: true },
    ]);
    const copied = join(outDir, "harbor", "task-a", "source");
    await expect(readFile(join(copied, "tests", "fixtures", "data.json"), "utf8")).resolves.toBe("{}");
    await expect(readFile(join(copied, "solution", "solve.sh"))).rejects.toThrow();
  });
});

describe("readHarborTaskSpec", () => {
  it("reads a separate-verifier task built from Dockerfiles (selfbench)", async () => {
    await writeFiles(dir, {
      "task.toml": `
schema_version = "1.4"
artifacts = ["/opt/selfbench/agent.patch"]

[task]
name = "dari-ai/nextjs-1"

[agent]
user = "agent"

[verifier]
timeout_sec = 3600.0
user = "verifier"
environment_mode = "separate"

[verifier.env]
CI = "1"
JUDGE_MODEL = "\${JUDGE_MODEL:-small}"

[[verifier.collect]]
service = "main"
user = "root"
timeout_sec = 60.0
command = "git diff > /opt/selfbench/agent.patch"
`,
      "instruction.md": "Fix the cookie bug.\n",
      "environment/Dockerfile": "FROM node:22\nWORKDIR /app\nUSER agent\n",
      "tests/Dockerfile": "FROM node:22\nWORKDIR /app\nCOPY test.sh /tests/\n",
      "tests/test.sh": "exit 0",
      "tests/docker-compose.yaml": [
        "services:",
        "  main:",
        "    build: .",
        "    depends_on: { postgres: { condition: service_healthy } }",
        "  postgres:",
        "    image: postgres:16",
        "    environment: { POSTGRES_DB: sentry }",
      ].join("\n"),
    });

    const spec = await readHarborTaskSpec(dir, {});

    expect(spec).toEqual({
      name: "dari-ai/nextjs-1",
      instruction: "Fix the cookie bug.\n",
      agentUser: "agent",
      mcpServers: [],
      image: { kind: "dockerfile", contextDir: join(dir, "environment") },
      workdir: undefined,
      cpus: undefined,
      memoryMb: undefined,
      setupCommand: undefined,
      verifier: {
        timeoutMs: 3_600_000,
        user: "verifier",
        env: { CI: "1", JUDGE_MODEL: "small" },
        separate: {
          image: { kind: "dockerfile", contextDir: join(dir, "tests") },
          workdir: undefined,
          sidecars: { postgres: { image: "postgres:16", environment: { POSTGRES_DB: "sentry" } } },
        },
        collect: [{ user: "root", timeoutMs: 60_000, command: "git diff > /opt/selfbench/agent.patch" }],
      },
      artifacts: ["/opt/selfbench/agent.patch"],
    });

    // main is the verifier itself, so settings beyond build and depends_on would be lost.
    await writeFiles(dir, { "tests/docker-compose.yaml": "services: { main: { build: ., environment: { A: b } } }" });
    await expect(readHarborTaskSpec(dir, {})).rejects.toThrow("main must exist and set only build and depends_on");
  });

  it("reads a shared-verifier task on a registry image (MiMo)", async () => {
    await writeFiles(dir, {
      "task.toml": `
[verifier]
timeout_sec = 240.0

[verifier.env]
GA_JUDGE_KEY = "\${HF_TOKEN}"

[environment]
docker_image = "docker.io/xiaomimimo/mimo@sha256:abc"
workdir = "/work/workspace"
cpus = 2
memory_mb = 8192

[environment.healthcheck]
command = "bash /var/lib/mimo/setup.sh"

[[environment.mcp_servers]]
name = "dealcloud"
transport = "streamable-http"
url = "http://127.0.0.1:39101/mcp"
`,
      "instruction.md": "Answer the question.",
      "environment/Dockerfile": "FROM docker.io/xiaomimimo/mimo@sha256:abc\n",
    });

    const spec = await readHarborTaskSpec(dir, { HF_TOKEN: "hf_x" });

    expect(spec.name).toBe(dir);
    expect(spec.image).toEqual({ kind: "registry", ref: "docker.io/xiaomimimo/mimo@sha256:abc" });
    expect(spec.workdir).toBe("/work/workspace");
    expect([spec.cpus, spec.memoryMb]).toEqual([2, 8192]);
    expect(spec.setupCommand).toBe("bash /var/lib/mimo/setup.sh");
    expect(spec.agentUser).toBeUndefined();
    expect(spec.mcpServers).toEqual([{ name: "dealcloud", url: "http://127.0.0.1:39101/mcp" }]);
    expect(spec.verifier).toEqual({
      timeoutMs: 240_000,
      user: "root",
      env: { GA_JUDGE_KEY: "hf_x" },
      separate: undefined,
      collect: [],
    });
    await expect(readHarborTaskSpec(dir, {})).rejects.toThrow("needs HF_TOKEN");
    const toml = join(dir, "task.toml");
    await writeFile(toml, (await readFile(toml, "utf8")).replace('"streamable-http"', '"stdio"'));
    await expect(readHarborTaskSpec(dir, { HF_TOKEN: "hf_x" })).rejects.toThrow("stdio is not supported");
  });
});

describe("substituteEnv", () => {
  it("fills references, falls back to defaults, and keeps literal text", () => {
    expect(
      substituteEnv({ A: "${X}/v1", B: "${Y:-fallback}", C: "plain" }, { X: "https://host" }),
    ).toEqual({ A: "https://host/v1", B: "fallback", C: "plain" });
    expect(() => substituteEnv({ A: "${MISSING}" }, {})).toThrow("needs MISSING");
  });
});

describe("parseHarborReward", () => {
  const test = { exitCode: 1, stdout: "", stderr: "boom" };

  it("reads reward.txt or the reward field of reward.json", () => {
    expect(parseHarborReward("txt\n1\n", test)).toBe(1);
    expect(parseHarborReward("txt\n0.25", test)).toBe(0.25);
    expect(parseHarborReward('json\n{"reward": 0, "fail_to_pass": 0}', test)).toBe(0);
  });

  it("refuses to score a missing or out-of-range reward", () => {
    expect(() => parseHarborReward("none\n", test)).toThrow("wrote no reward (test.sh exited 1): boom");
    expect(() => parseHarborReward("txt\n", test)).toThrow("in [0, 1]");
    expect(() => parseHarborReward("txt\n2", test)).toThrow("in [0, 1]");
    expect(() => parseHarborReward('json\n{"score": 1}', test)).toThrow("in [0, 1]");
  });
});

describe("e2bDockerfile", () => {
  it("frees uid 1000 for the image and unquotes plain ENV values", () => {
    expect(
      e2bDockerfile(
        [
          'FROM python:3.13',
          'ENV PYTHONHASHSEED="0"',
          'ENV NODE_OPTIONS "--max-old-space-size=5120"',
          'ENV GREETING="hello world"',
          'ENV HOME=/home/verifier',
          'RUN echo "1"',
        ].join("\n"),
      ),
    ).toBe(
      [
        'FROM python:3.13',
        'USER root',
        'RUN if id -u user >/dev/null 2>&1 && [ "$(id -u user)" = 1000 ]; then usermod -u 61000 user && groupmod -g 61000 user; fi',
        'ENV PYTHONHASHSEED=0',
        'ENV NODE_OPTIONS --max-old-space-size=5120',
        'ENV GREETING="hello world"',
        'ENV HOME=/home/verifier',
        'RUN echo "1"',
      ].join("\n"),
    );
  });
});

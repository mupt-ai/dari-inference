import { mkdtemp, readFile, readdir, rm } from "node:fs/promises";
import { join } from "node:path";
import { tmpdir } from "node:os";
import { afterEach, beforeEach, describe, expect, it } from "vitest";
import {
  appendJsonl,
  ensureParent,
  pathExists,
  readJson,
  readJsonl,
  writeJson,
  writeTextAtomically,
} from "./json.js";

let dir: string;

beforeEach(async () => {
  dir = await mkdtemp(join(tmpdir(), "llm-router-storage-test-"));
});

afterEach(async () => {
  await rm(dir, { recursive: true, force: true });
});

describe("json storage", () => {
  it("creates parents and appends JSONL records", async () => {
    const path = join(dir, "nested", "records.jsonl");
    await ensureParent(path);
    await appendJsonl(path, { a: 1 });
    await appendJsonl(path, { b: "two" });

    expect(await readFile(path, "utf8")).toBe('{"a":1}\n{"b":"two"}\n');
  });

  it("reads JSON and JSONL and reports whether paths exist", async () => {
    const jsonPath = join(dir, "value.json");
    const jsonlPath = join(dir, "records.jsonl");
    await writeJson(jsonPath, { ok: true });
    await appendJsonl(jsonlPath, { index: 1 });
    await appendJsonl(jsonlPath, { index: 2 });

    expect(await readJson(jsonPath)).toEqual({ ok: true });
    expect(await readJsonl(jsonlPath)).toEqual([{ index: 1 }, { index: 2 }]);
    expect(await pathExists(jsonPath)).toBe(true);
    expect(await pathExists(join(dir, "missing.json"))).toBe(false);
  });

  it("atomically writes pretty JSON with a trailing newline", async () => {
    const path = join(dir, "nested", "value.json");
    await writeJson(path, { ok: true, values: [1, 2] });

    expect(await readFile(path, "utf8")).toBe('{\n  "ok": true,\n  "values": [\n    1,\n    2\n  ]\n}\n');
    expect(await readdir(join(dir, "nested"))).toEqual(["value.json"]);
  });

  it("atomically replaces text without leaving a temporary file", async () => {
    const path = join(dir, "nested", "records.jsonl");
    await writeTextAtomically(path, "first\n");
    await writeTextAtomically(path, "second\n");

    expect(await readFile(path, "utf8")).toBe("second\n");
    expect(await readdir(join(dir, "nested"))).toEqual(["records.jsonl"]);
  });
});

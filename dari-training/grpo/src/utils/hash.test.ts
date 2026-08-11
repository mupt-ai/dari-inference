import { mkdtemp, mkdir, rm, symlink, writeFile } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join } from "node:path";

import { afterEach, describe, expect, it } from "vitest";

import { hashDirectoryContents, hashJson, sha256Hex, stableJson } from "./hash.js";

const temporaryDirectories: string[] = [];

async function temporaryDirectory(): Promise<string> {
  const directory = await mkdtemp(join(tmpdir(), "dari-training-hash-"));
  temporaryDirectories.push(directory);
  return directory;
}

afterEach(async () => {
  await Promise.all(
    temporaryDirectories.splice(0).map(async (directory) =>
      await rm(directory, { recursive: true, force: true })
    ),
  );
});

describe("stable hashes", () => {
  it("canonicalizes JSON values and object key order", () => {
    expect(stableJson(null)).toBe("null");
    expect(stableJson(undefined)).toBe('"__undefined__"');
    expect(stableJson("text")).toBe('"text"');
    expect(stableJson(3.5)).toBe("3.5");
    expect(stableJson(Number.POSITIVE_INFINITY)).toBe("null");
    expect(stableJson(true)).toBe("true");
    expect(stableJson([2, undefined, "x"])).toBe('[2,"__undefined__","x"]');
    expect(stableJson({ z: 1, omitted: undefined, a: { d: 2, c: 1 } })).toBe(
      '{"a":{"c":1,"d":2},"z":1}',
    );
    expect(stableJson(12n)).toBe('"12"');
  });

  it("hashes strings and equivalent objects deterministically", () => {
    expect(sha256Hex("abc")).toBe(
      "sha256:ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad",
    );
    expect(hashJson({ b: 2, a: 1 })).toBe(hashJson({ a: 1, b: 2 }));
    expect(hashJson({ a: 1 })).not.toBe(hashJson({ a: 2 }));
  });
});

describe("directory content hashes", () => {
  it("includes nested files and symbolic-link targets independent of creation order", async () => {
    const first = await temporaryDirectory();
    await mkdir(join(first, "nested"));
    await writeFile(join(first, "z.txt"), "last");
    await writeFile(join(first, "nested", "a.txt"), "first");
    await symlink("nested/a.txt", join(first, "link"));

    const second = await temporaryDirectory();
    await symlink("nested/a.txt", join(second, "link"));
    await mkdir(join(second, "nested"));
    await writeFile(join(second, "nested", "a.txt"), "first");
    await writeFile(join(second, "z.txt"), "last");

    expect(await hashDirectoryContents(first)).toBe(await hashDirectoryContents(second));

    await writeFile(join(second, "nested", "a.txt"), "changed");
    expect(await hashDirectoryContents(first)).not.toBe(await hashDirectoryContents(second));
  });

  it("can omit generated directory names at every depth", async () => {
    const directory = await temporaryDirectory();
    await mkdir(join(directory, "kept", "cache"), { recursive: true });
    await mkdir(join(directory, "cache"));
    await writeFile(join(directory, "source.txt"), "source");
    await writeFile(join(directory, "cache", "root.txt"), "ignored");
    await writeFile(join(directory, "kept", "cache", "nested.txt"), "ignored too");

    const before = await hashDirectoryContents(directory, { skipDirectoryNames: ["cache"] });
    await writeFile(join(directory, "cache", "root.txt"), "changed");
    await writeFile(join(directory, "kept", "cache", "nested.txt"), "changed");
    expect(await hashDirectoryContents(directory, { skipDirectoryNames: ["cache"] })).toBe(before);

    expect(await hashDirectoryContents(directory)).not.toBe(before);
  });
});

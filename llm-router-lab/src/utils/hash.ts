import { createHash } from "node:crypto";
import { createReadStream } from "node:fs";
import { lstat, readdir, readlink } from "node:fs/promises";
import { join, relative, sep } from "node:path";

export function sha256Hex(value: string): string {
  return `sha256:${createHash("sha256").update(value).digest("hex")}`;
}

export function hashJson(value: unknown): string {
  return sha256Hex(stableJson(value));
}

export function stableJson(value: unknown): string {
  if (value === null) return "null";
  if (value === undefined) return '"__undefined__"';
  if (typeof value === "string") return JSON.stringify(value);
  if (typeof value === "number") return Number.isFinite(value) ? JSON.stringify(value) : "null";
  if (typeof value === "boolean") return JSON.stringify(value);
  if (Array.isArray(value)) return `[${value.map(stableJson).join(",")}]`;
  if (typeof value === "object") {
    const entries = Object.entries(value as Record<string, unknown>)
      .filter(([, entry]) => entry !== undefined)
      .sort(([left], [right]) => left.localeCompare(right));
    return `{${entries.map(([key, entry]) => `${JSON.stringify(key)}:${stableJson(entry)}`).join(",")}}`;
  }
  return JSON.stringify(String(value));
}

export async function hashDirectoryContents(rootDir: string, options: { skipDirectoryNames?: readonly string[] | undefined } = {}): Promise<string> {
  const hash = createHash("sha256");
  const skipDirectoryNames = new Set(options.skipDirectoryNames ?? []);

  async function visit(dir: string): Promise<void> {
    const entries = (await readdir(dir, { withFileTypes: true })).sort((a, b) => a.name.localeCompare(b.name));
    for (const entry of entries) {
      if (entry.isDirectory() && skipDirectoryNames.has(entry.name)) continue;

      const path = join(dir, entry.name);
      const relPath = relative(rootDir, path).split(sep).join("/");
      const stat = await lstat(path);

      if (stat.isDirectory()) {
        hash.update(`dir\0${relPath}\0${stat.mode}\0`);
        await visit(path);
        continue;
      }

      if (stat.isSymbolicLink()) {
        hash.update(`symlink\0${relPath}\0${stat.mode}\0${await readlink(path)}\0`);
        continue;
      }

      if (stat.isFile()) {
        hash.update(`file\0${relPath}\0${stat.mode}\0${stat.size}\0`);
        for await (const chunk of createReadStream(path)) {
          hash.update(chunk);
        }
        hash.update("\0");
        continue;
      }

      hash.update(`other\0${relPath}\0${stat.mode}\0`);
    }
  }

  await visit(rootDir);
  return `sha256:${hash.digest("hex")}`;
}

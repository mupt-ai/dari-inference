import { readFile } from "node:fs/promises";
import path from "node:path";

export type ForgeManifest = {
  name: string;
  entrypoint: string;
  runtime: "node20" | string;
  harness: "pi-steppable" | string;
  include: string[];
};

export type BuildManifest = {
  schemaVersion: 1;
  name: string;
  entrypoint: "agent.mjs";
  runtime: string;
  harness: string;
  includes: string[];
};

export const defaultManifest: ForgeManifest = {
  name: path.basename(process.cwd()),
  entrypoint: "agent.ts",
  runtime: "node20",
  harness: "pi-steppable",
  include: ["AGENTS.md", "CLAUDE.md", ".agents/**", ".pi/extensions/**"],
};

export async function loadManifest(projectDir = process.cwd()): Promise<ForgeManifest> {
  const file = path.join(projectDir, "forge.yml");
  let text: string;
  try {
    text = await readFile(file, "utf8");
  } catch (error: unknown) {
    if ((error as NodeJS.ErrnoException).code === "ENOENT") return { ...defaultManifest, name: path.basename(projectDir) };
    throw error;
  }
  return { ...defaultManifest, ...parseSimpleYaml(text) };
}

export function toBuildManifest(manifest: ForgeManifest): BuildManifest {
  return {
    schemaVersion: 1,
    name: manifest.name,
    entrypoint: "agent.mjs",
    runtime: manifest.runtime,
    harness: manifest.harness,
    includes: manifest.include,
  };
}

function parseSimpleYaml(text: string): Partial<ForgeManifest> {
  const result: Record<string, unknown> = {};
  const lines = text.split(/\r?\n/);
  for (let i = 0; i < lines.length; i += 1) {
    const raw = lines[i];
    const line = raw.replace(/#.*$/, "").trimEnd();
    if (!line.trim()) continue;
    const match = /^(\w+):\s*(.*)$/.exec(line);
    if (!match) continue;
    const [, key, value] = match;
    if (value) {
      result[key] = stripQuotes(value.trim());
      continue;
    }
    const items: string[] = [];
    while (i + 1 < lines.length && /^\s+-\s+/.test(lines[i + 1])) {
      i += 1;
      items.push(stripQuotes(lines[i].replace(/^\s+-\s+/, "").trim()));
    }
    result[key] = items;
  }
  return result as Partial<ForgeManifest>;
}

function stripQuotes(value: string): string {
  return value.replace(/^['"]|['"]$/g, "");
}

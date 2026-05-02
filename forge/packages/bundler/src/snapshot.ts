import { mkdir, readdir, stat, copyFile, rm } from "node:fs/promises";
import path from "node:path";
import { minimatch } from "minimatch";

export async function createSnapshot(projectDir: string, include: string[], outDir: string): Promise<string> {
  const snapshotDir = path.join(outDir, "snapshot");
  await rm(snapshotDir, { recursive: true, force: true });
  await mkdir(snapshotDir, { recursive: true });

  const files = await listFiles(projectDir);
  const selected = files.filter((relative) => include.some((pattern) => matches(relative, pattern)));
  for (const relative of selected) {
    const src = path.join(projectDir, relative);
    const dst = path.join(snapshotDir, relative);
    await mkdir(path.dirname(dst), { recursive: true });
    await copyFile(src, dst);
  }

  // MVP stores an unpacked snapshot directory. The open manifest name remains snapshot.tar.zst
  // so a future compressor can replace this without changing callers.
  return snapshotDir;
}

async function listFiles(dir: string, root = dir): Promise<string[]> {
  const entries = await readdir(dir, { withFileTypes: true });
  const files: string[] = [];
  for (const entry of entries) {
    if (["node_modules", ".git", ".forge"].includes(entry.name)) continue;
    const full = path.join(dir, entry.name);
    if (entry.isDirectory()) files.push(...(await listFiles(full, root)));
    else if (entry.isFile()) files.push(path.relative(root, full));
  }
  return files;
}

function matches(relative: string, pattern: string): boolean {
  if (pattern.endsWith("/**")) {
    const prefix = pattern.slice(0, -3);
    return relative === prefix || relative.startsWith(`${prefix}/`);
  }
  return minimatch(relative, pattern, { dot: true }) || relative === pattern;
}

import { createWriteStream } from "node:fs";
import { mkdir, stat } from "node:fs/promises";
import { dirname, join } from "node:path";
import { Readable } from "node:stream";
import { pipeline } from "node:stream/promises";

/**
 * Files a Harbor task needs for agent execution and official verification.
 * `solution/` (gold patch and solve script) is deliberately never listed and
 * must never be downloaded: nothing under the run directory may contain the
 * answer.
 */
export const HARBOR_TASK_FILES = [
  "task.toml",
  "instruction.md",
  "environment/Dockerfile",
  "environment/repo.tar.gz",
  "tests/test.sh",
  "tests/test.patch",
] as const;

const HUB_BASE = "https://huggingface.co";

export async function resolveHarborDatasetRevision(dataset: string): Promise<string> {
  const response = await hubFetch(`${HUB_BASE}/api/datasets/${dataset}`);
  const parsed = (await response.json()) as { sha?: unknown };
  if (typeof parsed.sha !== "string" || parsed.sha.length === 0) {
    throw new Error(`Hugging Face dataset ${dataset} did not report a revision sha`);
  }
  return parsed.sha;
}

export async function listHarborTaskIds(dataset: string, revision: string): Promise<string[]> {
  const entries: Array<{ type?: unknown; path?: unknown }> = [];
  let url: string | undefined =
    `${HUB_BASE}/api/datasets/${dataset}/tree/${revision}?limit=1000`;
  while (url !== undefined) {
    const response = await hubFetch(url);
    entries.push(...((await response.json()) as Array<{ type?: unknown; path?: unknown }>));
    const link = response.headers.get("link");
    const next = link?.match(/<([^>]+)>;\s*rel="next"/);
    url = next?.[1];
  }
  const taskIds = entries
    .filter((entry) => entry.type === "directory" && typeof entry.path === "string")
    .map((entry) => entry.path as string)
    .filter((path) => !path.startsWith("."));
  if (taskIds.length === 0) {
    throw new Error(`Hugging Face dataset ${dataset}@${revision} lists no task directories`);
  }
  return taskIds.sort();
}

/**
 * Downloads one task's execution and verification files into
 * `<destDir>/<relative path>`. Existing files with a plausible size are kept,
 * so resumes and reruns do not refetch the multi-megabyte repo archives.
 */
export async function downloadHarborTaskFiles(options: {
  dataset: string;
  revision: string;
  taskId: string;
  destDir: string;
}): Promise<void> {
  for (const file of HARBOR_TASK_FILES) {
    const destPath = join(options.destDir, file);
    if (await fileHasContent(destPath)) continue;
    await mkdir(dirname(destPath), { recursive: true });
    const url = `${HUB_BASE}/datasets/${options.dataset}/resolve/${options.revision}/${options.taskId}/${file}`;
    const response = await hubFetch(url);
    if (response.body === null) throw new Error(`Empty response body for ${url}`);
    const partPath = `${destPath}.download`;
    await pipeline(Readable.fromWeb(response.body), createWriteStream(partPath));
    const { rename } = await import("node:fs/promises");
    await rename(partPath, destPath);
    if (!(await fileHasContent(destPath))) {
      throw new Error(`Downloaded ${url} but the file is empty`);
    }
  }
}

async function fileHasContent(path: string): Promise<boolean> {
  try {
    return (await stat(path)).size > 0;
  } catch {
    return false;
  }
}

async function hubFetch(url: string): Promise<Response> {
  const token = process.env["HF_TOKEN"] ?? process.env["HUGGING_FACE_HUB_TOKEN"];
  const response = await fetch(url, {
    headers: token === undefined ? {} : { authorization: `Bearer ${token}` },
    redirect: "follow",
  });
  if (!response.ok) {
    throw new Error(`Hugging Face request failed (${response.status} ${response.statusText}): ${url}`);
  }
  return response;
}

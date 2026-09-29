// Harbor datasets on the Hugging Face Hub: every directory holding a
// task.toml is a task, wherever it sits in the dataset.
import { createWriteStream } from "node:fs";
import { mkdir, rename, stat } from "node:fs/promises";
import { dirname, join } from "node:path";
import { Readable } from "node:stream";
import { pipeline } from "node:stream/promises";

const HUB_BASE = "https://huggingface.co";

export async function resolveHarborDatasetRevision(dataset: string): Promise<string> {
  const response = await hubFetch(`${HUB_BASE}/api/datasets/${dataset}`);
  const parsed = (await response.json()) as { sha?: unknown };
  if (typeof parsed.sha !== "string" || parsed.sha.length === 0) {
    throw new Error(`Hugging Face dataset ${dataset} did not report a revision sha`);
  }
  return parsed.sha;
}

/** Task directories (paths within the dataset): those holding a task.toml. */
export async function listHarborTaskDirs(dataset: string, revision: string): Promise<string[]> {
  const dirs = (await listTree(dataset, revision, "", true))
    .filter((entry) => entry.type === "file" && entry.path.endsWith("/task.toml"))
    .map((entry) => entry.path.slice(0, -"/task.toml".length));
  if (dirs.length === 0) throw new Error(`Hugging Face dataset ${dataset}@${revision} lists no task directories`);
  return dirs.sort();
}

/**
 * Downloads one task directory into `destDir`, except solution/: nothing under
 * the run directory may contain the answer. Files already present with content
 * are kept, so resumes do not refetch large archives.
 */
export async function downloadHarborTask(options: {
  dataset: string;
  revision: string;
  taskDir: string;
  destDir: string;
}): Promise<void> {
  const files = (await listTree(options.dataset, options.revision, options.taskDir, true))
    .filter((entry) => entry.type === "file")
    .map((entry) => entry.path.slice(options.taskDir.length + 1))
    .filter((path) => path !== "" && !path.startsWith("solution/"));
  for (const file of files) {
    const destPath = join(options.destDir, file);
    if (await fileHasContent(destPath)) continue;
    await mkdir(dirname(destPath), { recursive: true });
    const url = `${HUB_BASE}/datasets/${options.dataset}/resolve/${options.revision}/${options.taskDir}/${file}`;
    const response = await hubFetch(url);
    if (response.body === null) throw new Error(`Empty response body for ${url}`);
    const partPath = `${destPath}.download`;
    await pipeline(Readable.fromWeb(response.body), createWriteStream(partPath));
    await rename(partPath, destPath);
  }
}

async function listTree(
  dataset: string,
  revision: string,
  path: string,
  recursive = false,
): Promise<Array<{ type: string; path: string }>> {
  const entries: Array<{ type: string; path: string }> = [];
  let url: string | undefined =
    `${HUB_BASE}/api/datasets/${dataset}/tree/${revision}${path === "" ? "" : `/${path}`}` +
    `?limit=1000${recursive ? "&recursive=true" : ""}`;
  while (url !== undefined) {
    const response = await hubFetch(url);
    entries.push(...((await response.json()) as Array<{ type: string; path: string }>));
    url = response.headers.get("link")?.match(/<([^>]+)>;\s*rel="next"/)?.[1];
  }
  return entries;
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

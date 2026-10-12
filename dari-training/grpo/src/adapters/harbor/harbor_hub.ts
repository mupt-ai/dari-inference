// Harbor datasets on the Hugging Face Hub: every directory holding a
// task.toml is a task, wherever it sits in the dataset.
import { createWriteStream } from "node:fs";
import { mkdir, readFile, rename, stat, writeFile } from "node:fs/promises";
import { dirname, join } from "node:path";
import { Readable } from "node:stream";
import { pipeline } from "node:stream/promises";

const HUB_BASE = "https://huggingface.co";
export const DOWNLOAD_COMPLETE_MARKER = ".harbor-download-complete";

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
  // A finished download records its revision, so resumes skip the Hub
  // entirely instead of re-listing hundreds of task trees.
  const marker = join(options.destDir, DOWNLOAD_COMPLETE_MARKER);
  if ((await readFile(marker, "utf8").catch(() => "")) === options.revision) return;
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
  await writeFile(marker, options.revision);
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

const HUB_FETCH_ATTEMPTS = 8;

// Dropped connections, rate limits, and server errors are retried with
// backoff: one flaky request must not fail a run fetching hundreds of tasks.
async function hubFetch(url: string): Promise<Response> {
  const token = process.env["HF_TOKEN"] ?? process.env["HUGGING_FACE_HUB_TOKEN"];
  for (let attempt = 1; ; attempt += 1) {
    let response: Response;
    try {
      response = await fetch(url, {
        headers: token === undefined ? {} : { authorization: `Bearer ${token}` },
        redirect: "follow",
      });
    } catch (error) {
      if (attempt >= HUB_FETCH_ATTEMPTS) throw error;
      await new Promise((resolve) => setTimeout(resolve, 2_000 * attempt));
      continue;
    }
    if (response.ok) return response;
    const retryable = response.status === 429 || response.status >= 500;
    if (!retryable || attempt >= HUB_FETCH_ATTEMPTS) {
      throw new Error(`Hugging Face request failed (${response.status} ${response.statusText}): ${url}`);
    }
    // Hub rate limits reset over minutes; honor Retry-After when given.
    const retryAfterSeconds = Number(response.headers.get("retry-after"));
    await new Promise((resolve) => setTimeout(
      resolve,
      Number.isFinite(retryAfterSeconds) && retryAfterSeconds > 0
        ? retryAfterSeconds * 1_000
        : Math.min(10_000 * 2 ** (attempt - 1), 300_000),
    ));
  }
}

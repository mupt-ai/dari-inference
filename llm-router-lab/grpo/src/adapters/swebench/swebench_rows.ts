import { readFile } from "node:fs/promises";

const HF_ROWS_URL = "https://datasets-server.huggingface.co/rows";
const HF_PAGE_SIZE = 100;

export interface SwebenchTaskRow extends Record<string, unknown> {
  repo?: string | undefined;
  repo_url?: string | undefined;
  instance_id?: string | undefined;
  base_commit?: string | undefined;
  problem_statement?: unknown;
  test_patch?: string | undefined;
  version?: string | undefined;
  environment_setup_commit?: string | undefined;
  FAIL_TO_PASS?: unknown;
  PASS_TO_PASS?: unknown;
}

export async function readTaskRowFromFile(path: string, instanceId: string | undefined): Promise<SwebenchTaskRow> {
  const text = await readFile(path, "utf8");
  const rows = parseTaskRows(text);
  if (instanceId) {
    const row = rows.find((candidate) => candidate.instance_id === instanceId);
    if (!row) throw new Error(`Instance ${instanceId} was not found in ${path}`);
    return row;
  }
  if (rows.length !== 1) throw new Error(`--instance-id is required when ${path} contains ${rows.length} rows`);
  return rows[0]!;
}

export function parseTaskRows(text: string): SwebenchTaskRow[] {
  const trimmed = text.trim();
  if (!trimmed) throw new Error("Task JSON file is empty");

  try {
    return normalizeTaskRows(JSON.parse(trimmed));
  } catch {
    const jsonlRows = trimmed
      .split(/\r?\n/)
      .map((line) => line.trim())
      .filter(Boolean)
      .map((line) => JSON.parse(line));
    return normalizeTaskRows(jsonlRows);
  }
}

export function normalizeTaskRows(parsed: unknown): SwebenchTaskRow[] {
  const rows = Array.isArray(parsed) ? parsed : [parsed];
  if (!rows.every(isRecord)) throw new Error("Task JSON must contain an object, JSON array of objects, or JSONL objects");
  return rows as SwebenchTaskRow[];
}

export async function fetchTaskRowFromHf(options: { dataset: string; config: string; split: string; instanceId: string }): Promise<SwebenchTaskRow> {
  const [row] = await fetchTaskRowsByInstanceIdFromHf({ ...options, instanceIds: [options.instanceId] });
  if (row === undefined) throw new Error(`Instance ${options.instanceId} was not found in ${options.dataset}/${options.split}`);
  return row;
}

export async function fetchTaskRowsByInstanceIdFromHf(options: {
  dataset: string;
  config: string;
  split: string;
  instanceIds: string[];
}): Promise<SwebenchTaskRow[]> {
  const orderedInstanceIds = uniqueStrings(options.instanceIds);
  const remaining = new Set(orderedInstanceIds);
  const found = new Map<string, SwebenchTaskRow>();
  if (remaining.size === 0) return [];

  for (let offset = 0; remaining.size > 0; offset += HF_PAGE_SIZE) {
    const url = hfRowsUrl(options, offset, HF_PAGE_SIZE);
    const payload = await fetchJsonWithRetry(url, hfTokenHeader());
    if (!isRecord(payload) || !Array.isArray(payload.rows)) throw new Error("Unexpected Hugging Face rows response");
    for (const entry of payload.rows) {
      if (!isRecord(entry) || !isRecord(entry.row)) continue;
      const row = entry.row as SwebenchTaskRow;
      if (typeof row.instance_id === "string" && remaining.has(row.instance_id)) {
        found.set(row.instance_id, withDatasetMetadata(row, options));
        remaining.delete(row.instance_id);
      }
    }
    const pageLength = payload.rows.length;
    if (typeof payload.num_rows_total === "number") {
      if (offset + pageLength >= payload.num_rows_total) break;
    } else if (pageLength < HF_PAGE_SIZE) {
      break;
    }
  }

  if (remaining.size > 0) throw new Error(`Instances ${[...remaining].join(", ")} were not found in ${options.dataset}/${options.split}`);
  return orderedInstanceIds.map((instanceId) => found.get(instanceId)!);
}

export async function fetchSwebenchRowsFromHf(options: { dataset: string; config: string; split: string; offset: number; limit: number }): Promise<SwebenchTaskRow[]> {
  const rows: SwebenchTaskRow[] = [];
  let offset = options.offset;
  while (rows.length < options.limit) {
    const pageLimit = Math.min(HF_PAGE_SIZE, options.limit - rows.length);
    const payload = await fetchJsonWithRetry(hfRowsUrl(options, offset, pageLimit), hfTokenHeader());
    if (!isRecord(payload) || !Array.isArray(payload.rows)) throw new Error("Unexpected Hugging Face rows response");
    const pageLength = payload.rows.length;
    for (const entry of payload.rows) {
      if (!isRecord(entry) || !isRecord(entry.row)) continue;
      rows.push(withDatasetMetadata(entry.row as SwebenchTaskRow, options));
      if (rows.length >= options.limit) break;
    }
    if (pageLength === 0) break;
    offset += pageLength;
    if (typeof payload.num_rows_total === "number") {
      if (offset >= payload.num_rows_total) break;
    } else if (pageLength < pageLimit) {
      break;
    }
  }
  return rows;
}

export function uniqueStrings(values: string[]): string[] {
  const unique: string[] = [];
  for (const value of values) {
    if (!unique.includes(value)) unique.push(value);
  }
  return unique;
}

export function requiredRowString(row: SwebenchTaskRow, name: keyof SwebenchTaskRow & string): string {
  const value = row[name];
  if (typeof value !== "string" || value.length === 0) throw new Error(`SWE-bench row is missing ${name}`);
  return value;
}

export function optionalRowString(row: SwebenchTaskRow, name: keyof SwebenchTaskRow & string): string | undefined {
  const value = row[name];
  if (value === undefined || value === null || value === "") return undefined;
  if (typeof value !== "string") throw new Error(`SWE-bench row ${name} must be a string`);
  return value;
}

function hfRowsUrl(options: { dataset: string; config: string; split: string }, offset: number, length: number): URL {
  const url = new URL(HF_ROWS_URL);
  url.searchParams.set("dataset", options.dataset);
  url.searchParams.set("config", options.config);
  url.searchParams.set("split", options.split);
  url.searchParams.set("offset", String(offset));
  url.searchParams.set("length", String(length));
  return url;
}

async function fetchJsonWithRetry(url: URL, headers: Record<string, string>): Promise<unknown> {
  let lastError = "";
  for (let attempt = 1; attempt <= 4; attempt += 1) {
    const response = await fetch(url, { headers });
    const text = await response.text();
    if (response.ok) return JSON.parse(text) as unknown;
    lastError = `Hugging Face rows request failed (${response.status}): ${text}`;
    if (response.status < 500 || attempt === 4) break;
    await sleep(500 * attempt);
  }
  throw new Error(lastError);
}

function withDatasetMetadata(row: SwebenchTaskRow, options: { dataset: string; config: string; split: string }): SwebenchTaskRow {
  return {
    ...row,
    _dataset_name: options.dataset,
    _dataset_config: options.config,
    _dataset_split: options.split,
  };
}

function hfTokenHeader(): Record<string, string> {
  const token = process.env.HF_TOKEN ?? process.env.HUGGING_FACE_HUB_TOKEN;
  return token ? { Authorization: `Bearer ${token}` } : {};
}

async function sleep(ms: number): Promise<void> {
  await new Promise((resolve) => setTimeout(resolve, ms));
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return Boolean(value) && typeof value === "object" && !Array.isArray(value);
}

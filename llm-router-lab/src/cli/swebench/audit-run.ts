import { existsSync } from "node:fs";
import { isMainModule } from "../main-module.js";
import { mkdir, readFile, readdir, writeFile } from "node:fs/promises";
import { dirname, isAbsolute, join } from "node:path";
import { assertKnownFlags, booleanFlag, parseCli, requiredStringFlag, stringValueFlag } from "../args.js";
import { RESULT_DEBUG_DIR, RESULT_DEBUG_PATHS_DIR, RESULT_PATHS_FILE } from "../../agent/treeArtifacts.js";
import { writeJson } from "../../storage/jsonl.js";
import type { ModelRef } from "../../types.js";
import { nowIso } from "../../utils/time.js";
const OFFICIAL_SWEBENCH_VERIFIER_METADATA_FILE = "official-swebench-verifier.json";

const FLAGS = [
  "run-dir",
  "error-dir",
  "require-clean",
  "write-retry-lists",
  "out-dir",
  "recheck-list-file",
  "trace-rerun-list-file",
  "report-file",
  "scan-verifier-logs",
  "no-verifier-scan",
] as const;

const DEFAULT_ERROR_DIR = "recheck-errors";
const DEFAULT_RECHECK_LIST_FILE = "recheck-errors-retry-list.jsonl";
const DEFAULT_TRACE_RERUN_LIST_FILE = "trace-rerun-list.jsonl";
const DEFAULT_REPORT_FILE = "health-report.json";
const RETRY_PROGRESS_SUFFIX = "-progress.json";

/**
 * A completed row carries an authoritative boolean `test.passed`. Anything else is
 * either a still-invalid row (completed but no boolean) or a trace-bad row whose
 * status never reached "completed" and therefore needs fresh model generation.
 */
export type PathClass = "passed" | "failed" | "missing" | "trace_bad";

export interface AuditPathRow {
  taskId: string;
  pathId: string;
  status?: string | undefined;
  pathType?: string | undefined;
  startSnapshot?: string | undefined;
  finalSnapshot?: string | undefined;
  branchModel?: ModelRef | undefined;
  test?: { passed?: boolean | undefined; exitCode?: number | null | undefined } | undefined;
}

/** A verifier/recheck error that landed in an error-log dir instead of updating the row. */
export interface VerifierErrorEntry {
  taskId: string;
  pathId: string;
  error: string;
}

export interface RetryProgressSummary {
  file: string;
  pathCount?: number | undefined;
  checked?: number | undefined;
  errors?: number | undefined;
  complete: boolean;
}

export interface PoisonHit {
  taskId: string;
  pathId: string;
  pattern: string;
  source: string;
}

export interface RecheckSelector {
  taskId: string;
  pathId: string;
}

export interface TraceRerunSelector {
  taskId: string;
  pathId: string;
  previousStatus: string;
  previousTest?: AuditPathRow["test"] | undefined;
  hasFinalSnapshot: boolean;
  finalSnapshot?: string | undefined;
  pathType?: string | undefined;
  branchModel?: ModelRef | undefined;
}

export interface HealthViolation {
  code: string;
  message: string;
  count: number;
  remedy: string;
}

export interface RunHealthReport {
  runDir: string;
  total: number;
  passed: number;
  failed: number;
  missing: number;
  traceBad: number;
  completed: number;
  nonCompleted: number;
  statusHistogram: Record<string, number>;
  verifierErrorCount: number;
  poisonHitCount: number;
  nonCompletedRows: Array<{ taskId: string; pathId: string; status: string }>;
  rowsWithoutBooleanPassed: Array<{ taskId: string; pathId: string; status: string }>;
  retryProgresses: RetryProgressSummary[];
  recheckRetrySelectors: RecheckSelector[];
  traceRerunSelectors: TraceRerunSelector[];
  poisonHits: PoisonHit[];
  updatedAt: string;
}

export interface RunHealthInputs {
  runDir: string;
  rows: AuditPathRow[];
  verifierErrors: VerifierErrorEntry[];
  retryProgresses: RetryProgressSummary[];
  poisonHits: PoisonHit[];
}

// -------------------------------------------------------------------------------------------------
// Pure classification / poison detection
// -------------------------------------------------------------------------------------------------

export function classifyPathRow(row: Pick<AuditPathRow, "status" | "test">): PathClass {
  if (row.status !== "completed") return "trace_bad";
  if (typeof row.test?.passed !== "boolean") return "missing";
  return row.test.passed ? "passed" : "failed";
}

const POISON_PATTERNS: Array<{ name: string; test: (log: string, taskId: string) => boolean }> = [
  {
    // Django's official eval runs unittest via ./tests/runtests.py; pytest is not installed in its
    // testbed env. "No module named pytest" means the wrong runner produced this row's label.
    name: "django_pytest_missing_module",
    test: (log, taskId) => taskId.startsWith("django__") && /No module named pytest/i.test(log),
  },
  {
    // pytest-style node ids / summary lines on a Django unittest task also mean the label came from
    // the wrong parser and cannot be trusted.
    name: "django_pytest_unittest_mismatch",
    test: (log, taskId) =>
      taskId.startsWith("django__") &&
      (/\S+::\S+\s+(PASSED|FAILED|ERROR)\b/.test(log) || /=+\s*\d+\s+(passed|failed)\b.*=+/i.test(log)),
  },
];

export function detectPoisonedVerifierLog(log: string, taskId: string): string | undefined {
  for (const pattern of POISON_PATTERNS) {
    if (pattern.test(log, taskId)) return pattern.name;
  }
  return undefined;
}

export function recheckSelectorsFromErrors(
  errors: VerifierErrorEntry[],
  rowsByKey: Map<string, AuditPathRow>,
): RecheckSelector[] {
  const seen = new Set<string>();
  const selectors: RecheckSelector[] = [];
  for (const entry of errors) {
    const key = rowKey(entry.taskId, entry.pathId);
    // A stale error dir may reference a row that a later recheck already resolved. Only surface
    // errors whose row is still not authoritatively completed.
    const row = rowsByKey.get(key);
    if (row !== undefined && classifyPathRow(row) !== "trace_bad" && classifyPathRow(row) !== "missing") continue;
    if (seen.has(key)) continue;
    seen.add(key);
    selectors.push({ taskId: entry.taskId, pathId: entry.pathId });
  }
  return selectors;
}

export function traceRerunSelectorsFromRows(rows: AuditPathRow[], excludeKeys: Set<string>): TraceRerunSelector[] {
  const selectors: TraceRerunSelector[] = [];
  for (const row of rows) {
    if (classifyPathRow(row) !== "trace_bad") continue;
    if (excludeKeys.has(rowKey(row.taskId, row.pathId))) continue;
    selectors.push({
      taskId: row.taskId,
      pathId: row.pathId,
      previousStatus: row.status ?? "unknown",
      previousTest: row.test,
      hasFinalSnapshot: typeof row.finalSnapshot === "string",
      finalSnapshot: row.finalSnapshot,
      pathType: row.pathType,
      branchModel: row.branchModel,
    });
  }
  return selectors;
}

export function summarizeRunHealth(inputs: RunHealthInputs): RunHealthReport {
  const rowsByKey = new Map(inputs.rows.map((row) => [rowKey(row.taskId, row.pathId), row]));
  let passed = 0;
  let failed = 0;
  let missing = 0;
  let traceBad = 0;
  const statusHistogram: Record<string, number> = {};
  const nonCompletedRows: Array<{ taskId: string; pathId: string; status: string }> = [];
  const rowsWithoutBooleanPassed: Array<{ taskId: string; pathId: string; status: string }> = [];

  for (const row of inputs.rows) {
    const status = row.status ?? "unknown";
    statusHistogram[status] = (statusHistogram[status] ?? 0) + 1;
    const klass = classifyPathRow(row);
    if (klass === "passed") passed += 1;
    else if (klass === "failed") failed += 1;
    else if (klass === "missing") missing += 1;
    else traceBad += 1;
    if (status !== "completed") nonCompletedRows.push({ taskId: row.taskId, pathId: row.pathId, status });
    if (typeof row.test?.passed !== "boolean") rowsWithoutBooleanPassed.push({ taskId: row.taskId, pathId: row.pathId, status });
  }

  const recheckRetrySelectors = recheckSelectorsFromErrors(inputs.verifierErrors, rowsByKey);
  const recheckKeys = new Set(recheckRetrySelectors.map((selector) => rowKey(selector.taskId, selector.pathId)));
  const traceRerunSelectors = traceRerunSelectorsFromRows(inputs.rows, recheckKeys);

  return {
    runDir: inputs.runDir,
    total: inputs.rows.length,
    passed,
    failed,
    missing,
    traceBad,
    completed: passed + failed + missing,
    nonCompleted: nonCompletedRows.length,
    statusHistogram,
    verifierErrorCount: recheckRetrySelectors.length,
    poisonHitCount: inputs.poisonHits.length,
    nonCompletedRows,
    rowsWithoutBooleanPassed,
    retryProgresses: inputs.retryProgresses,
    recheckRetrySelectors,
    traceRerunSelectors,
    poisonHits: inputs.poisonHits,
    updatedAt: nowIso(),
  };
}

/**
 * The strict "clean required" invariant. A run is clean only when this returns []. Notably a
 * nonzero `nonCompleted` can never be presented as clean: it always surfaces here with a remedy.
 */
export function strictHealthViolations(report: RunHealthReport): HealthViolation[] {
  const violations: HealthViolation[] = [];
  if (report.verifierErrorCount > 0) {
    violations.push({
      code: "verifier_recheck_errors_remain",
      message: `${report.verifierErrorCount} rows have unresolved verifier/recheck infra errors`,
      count: report.verifierErrorCount,
      remedy: "reverify:swebench-results for the affected rows",
    });
  }
  if (report.traceRerunSelectors.length > 0) {
    violations.push({
      code: "trace_bad_rows_remain",
      message: `${report.traceRerunSelectors.length} non-completed trace-bad rows need fresh model regeneration`,
      count: report.traceRerunSelectors.length,
      remedy: "re-run collect:swebench-baselines with the same --out-dir to repair/resume the affected tasks",
    });
  }
  if (report.missing > 0) {
    violations.push({
      code: "completed_rows_missing_boolean_passed",
      message: `${report.missing} completed rows have no boolean test.passed`,
      count: report.missing,
      remedy: "reverify:swebench-results for the affected rows",
    });
  }
  if (report.poisonHitCount > 0) {
    violations.push({
      code: "poisoned_verifier_logs",
      message: `${report.poisonHitCount} rows have poisoned verifier logs (e.g. Django run under pytest)`,
      count: report.poisonHitCount,
      remedy: "reverify:swebench-results with the official verifier for the affected rows",
    });
  }
  // Retry-progress files are historical: the first full recheck permanently records its raw error
  // count even after later passes resolve every row. So they are reported (see retryProgresses) but
  // are not a strict blocker on their own — a genuinely incomplete retry leaves errored rows in the
  // error dir or non-completed rows behind, which the checks above already catch from current state.
  return violations;
}

export function isRunClean(report: RunHealthReport): boolean {
  return strictHealthViolations(report).length === 0;
}

// -------------------------------------------------------------------------------------------------
// IO layer
// -------------------------------------------------------------------------------------------------

export async function auditSwebenchRun(options: {
  runDir: string;
  errorDir?: string | undefined;
  scanVerifierLogs?: boolean | undefined;
  writeRetryLists?: boolean | undefined;
  outDir?: string | undefined;
  recheckListFile?: string | undefined;
  traceRerunListFile?: string | undefined;
  reportFile?: string | undefined;
}): Promise<{ report: RunHealthReport; violations: HealthViolation[]; clean: boolean }> {
  const inputs = await loadRunHealthInputs(options.runDir, {
    errorDir: options.errorDir ?? DEFAULT_ERROR_DIR,
    scanVerifierLogs: options.scanVerifierLogs === true,
  });
  const report = summarizeRunHealth(inputs);
  const violations = strictHealthViolations(report);
  const clean = violations.length === 0;

  const outDir = options.outDir ?? options.runDir;
  const reportPath = resolveInDir(outDir, options.reportFile ?? DEFAULT_REPORT_FILE);
  await writeJson(reportPath, { schemaVersion: 1, kind: "swebench_run_health_report", clean, violations, ...report });

  if (options.writeRetryLists === true) {
    await writeRetryLists(outDir, report, {
      recheckListFile: options.recheckListFile ?? DEFAULT_RECHECK_LIST_FILE,
      traceRerunListFile: options.traceRerunListFile ?? DEFAULT_TRACE_RERUN_LIST_FILE,
    });
  }

  return { report, violations, clean };
}

async function writeRetryLists(
  outDir: string,
  report: RunHealthReport,
  files: { recheckListFile: string; traceRerunListFile: string },
): Promise<void> {
  const recheckPath = resolveInDir(outDir, files.recheckListFile);
  await writeJsonl(recheckPath, report.recheckRetrySelectors.map((selector) => ({ taskId: selector.taskId, pathId: selector.pathId })));
  await writeJson(summaryPathFor(recheckPath), {
    schemaVersion: 1,
    kind: "swebench_recheck_retry_list_summary",
    output: recheckPath,
    count: report.recheckRetrySelectors.length,
    byTask: countByTask(report.recheckRetrySelectors),
    updatedAt: nowIso(),
  });

  const tracePath = resolveInDir(outDir, files.traceRerunListFile);
  // The plain list feeds recheck-style tooling; the .details.jsonl is the audited job list that
  // rerun:swebench-trace-paths consumes (previousStatus/previousTest/finalSnapshot).
  await writeJsonl(tracePath, report.traceRerunSelectors.map((selector) => ({ taskId: selector.taskId, pathId: selector.pathId })));
  await writeJsonl(
    detailsPathFor(tracePath),
    report.traceRerunSelectors.map((selector) =>
      compact({
        taskId: selector.taskId,
        pathId: selector.pathId,
        previousStatus: selector.previousStatus,
        previousTest: selector.previousTest,
        hasFinalSnapshot: selector.hasFinalSnapshot,
        finalSnapshot: selector.finalSnapshot,
        pathType: selector.pathType,
        branchModel: selector.branchModel,
      }),
    ),
  );
  await writeJson(summaryPathFor(tracePath), {
    schemaVersion: 1,
    kind: "swebench_trace_rerun_list_summary",
    output: tracePath,
    detailsOutput: detailsPathFor(tracePath),
    count: report.traceRerunSelectors.length,
    byTask: countByTask(report.traceRerunSelectors),
    byPreviousStatus: countBy(report.traceRerunSelectors, (selector) => selector.previousStatus),
    withoutFinalSnapshot: report.traceRerunSelectors.filter((selector) => !selector.hasFinalSnapshot).length,
    updatedAt: nowIso(),
  });
}

export async function loadRunHealthInputs(
  runDir: string,
  options: { errorDir: string; scanVerifierLogs: boolean },
): Promise<RunHealthInputs> {
  const tasksDir = join(runDir, "tasks");
  const taskIds = existsSync(tasksDir) ? (await readdir(tasksDir)).sort() : [];
  const rows: AuditPathRow[] = [];
  const poisonHits: PoisonHit[] = [];
  for (const taskId of taskIds) {
    const resultDir = join(tasksDir, taskId, "result");
    const pathsPath = join(resultDir, RESULT_PATHS_FILE);
    if (!existsSync(pathsPath)) continue;
    const taskRows = (await readJsonl(pathsPath)).flatMap((value) => parseAuditRow(value, taskId));
    rows.push(...taskRows);
    // Once a task is migrated to the official verifier, its row labels come from the official grader
    // and any pytest-poisoned logs left in debug artifacts are harmless history — skip them.
    const hasOfficialVerifier = existsSync(join(tasksDir, taskId, "prepared", OFFICIAL_SWEBENCH_VERIFIER_METADATA_FILE));
    if (options.scanVerifierLogs && !hasOfficialVerifier) poisonHits.push(...(await scanTaskVerifierLogs(resultDir, taskId, taskRows)));
  }

  const verifierErrors = await loadVerifierErrors(resolveInDir(runDir, options.errorDir));
  const retryProgresses = await loadRetryProgresses(runDir);

  return { runDir, rows, verifierErrors, retryProgresses, poisonHits };
}

async function scanTaskVerifierLogs(resultDir: string, taskId: string, rows: AuditPathRow[]): Promise<PoisonHit[]> {
  const hits: PoisonHit[] = [];
  const debugPathsDir = join(resultDir, RESULT_DEBUG_DIR, RESULT_DEBUG_PATHS_DIR);
  for (const row of rows) {
    const testResultPath = join(debugPathsDir, row.pathId, "test", "result.json");
    const parsed = await readJsonFile(testResultPath);
    if (parsed === undefined) continue;
    const log = [stringField(parsed, "stdout") ?? "", stringField(parsed, "stderr") ?? ""].join("\n");
    const pattern = detectPoisonedVerifierLog(log, taskId);
    if (pattern !== undefined) hits.push({ taskId, pathId: row.pathId, pattern, source: testResultPath });
  }
  return hits;
}

async function loadVerifierErrors(errorDir: string): Promise<VerifierErrorEntry[]> {
  if (!existsSync(errorDir)) return [];
  const entries: VerifierErrorEntry[] = [];
  for (const taskId of (await readdir(errorDir, { withFileTypes: true })).filter((entry) => entry.isDirectory())) {
    const taskDir = join(errorDir, taskId.name);
    for (const pathEntry of (await readdir(taskDir, { withFileTypes: true })).filter((entry) => entry.isDirectory())) {
      const resultPath = join(taskDir, pathEntry.name, "result.json");
      const parsed = await readJsonFile(resultPath);
      const error = stringField(parsed, "error");
      if (error === undefined) continue;
      entries.push({ taskId: taskId.name, pathId: pathEntry.name, error });
    }
  }
  return entries;
}

async function loadRetryProgresses(runDir: string): Promise<RetryProgressSummary[]> {
  const files = (await readdir(runDir)).filter((file) => file.endsWith(RETRY_PROGRESS_SUFFIX)).sort();
  const progresses: RetryProgressSummary[] = [];
  for (const file of files) {
    const parsed = await readJsonFile(join(runDir, file));
    if (parsed === undefined || stringField(parsed, "kind") !== "swebench_recheck_progress") continue;
    const pathCount = numberField(parsed, "pathCount");
    const checked = numberField(parsed, "checked");
    const errors = numberField(parsed, "errors");
    progresses.push({
      file,
      pathCount,
      checked,
      errors,
      complete: errors === 0 && pathCount !== undefined && checked !== undefined && checked >= pathCount,
    });
  }
  return progresses;
}

// -------------------------------------------------------------------------------------------------
// Small helpers
// -------------------------------------------------------------------------------------------------

function rowKey(taskId: string, pathId: string): string {
  return `${taskId}\0${pathId}`;
}

function parseAuditRow(value: unknown, taskId: string): AuditPathRow[] {
  if (!isRecord(value) || typeof value.pathId !== "string") return [];
  return [
    {
      taskId,
      pathId: value.pathId,
      status: stringField(value, "status"),
      pathType: stringField(value, "pathType"),
      startSnapshot: stringField(value, "startSnapshot"),
      finalSnapshot: stringField(value, "finalSnapshot"),
      branchModel: parseModelRef(value.branchModel),
      test: parseTest(value.test),
    },
  ];
}

function parseTest(value: unknown): AuditPathRow["test"] | undefined {
  if (!isRecord(value)) return undefined;
  return {
    ...(typeof value.passed === "boolean" ? { passed: value.passed } : {}),
    ...(typeof value.exitCode === "number" || value.exitCode === null ? { exitCode: value.exitCode } : {}),
  };
}

function parseModelRef(value: unknown): ModelRef | undefined {
  if (!isRecord(value) || typeof value.provider !== "string" || typeof value.model !== "string") return undefined;
  if (typeof value.thinkingLevel !== "string") return { provider: value.provider, model: value.model };
  return { provider: value.provider, model: value.model, thinkingLevel: value.thinkingLevel as NonNullable<ModelRef["thinkingLevel"]> };
}

function countByTask(selectors: Array<{ taskId: string }>): Record<string, number> {
  return countBy(selectors, (selector) => selector.taskId);
}

function countBy<T>(values: T[], keyFor: (value: T) => string): Record<string, number> {
  const counts: Record<string, number> = {};
  for (const value of values) {
    const key = keyFor(value);
    counts[key] = (counts[key] ?? 0) + 1;
  }
  return Object.fromEntries(Object.entries(counts).sort(([left], [right]) => left.localeCompare(right)));
}

function compact<T extends Record<string, unknown>>(value: T): T {
  for (const key of Object.keys(value)) if (value[key] === undefined) delete value[key];
  return value;
}

function resolveInDir(dir: string, file: string): string {
  return isAbsolute(file) ? file : join(dir, file);
}

function summaryPathFor(listPath: string): string {
  return listPath.replace(/\.jsonl$/, "").concat(".summary.json");
}

function detailsPathFor(listPath: string): string {
  return listPath.replace(/\.jsonl$/, "").concat(".details.jsonl");
}

async function readJsonl(path: string): Promise<unknown[]> {
  return (await readFile(path, "utf8"))
    .split(/\r?\n/)
    .map((line) => line.trim())
    .filter(Boolean)
    .map((line) => JSON.parse(line) as unknown);
}

async function writeJsonl(path: string, rows: unknown[]): Promise<void> {
  await mkdir(dirname(path), { recursive: true });
  await writeFile(path, rows.map((row) => JSON.stringify(row)).join("\n") + (rows.length === 0 ? "" : "\n"), "utf8");
}

async function readJsonFile(path: string): Promise<Record<string, unknown> | undefined> {
  if (!existsSync(path)) return undefined;
  try {
    const parsed = JSON.parse(await readFile(path, "utf8")) as unknown;
    return isRecord(parsed) ? parsed : undefined;
  } catch {
    return undefined;
  }
}

function stringField(record: unknown, field: string): string | undefined {
  return isRecord(record) && typeof record[field] === "string" ? record[field] : undefined;
}

function numberField(record: unknown, field: string): number | undefined {
  return isRecord(record) && typeof record[field] === "number" ? record[field] : undefined;
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return Boolean(value) && typeof value === "object" && !Array.isArray(value);
}

async function main(): Promise<void> {
  const parsed = parseCli(["audit-swebench-run", ...process.argv.slice(2)]);
  assertKnownFlags(parsed.flags, FLAGS, "audit:swebench-run");
  const scanVerifierLogs = booleanFlag(parsed.flags, "scan-verifier-logs") && !booleanFlag(parsed.flags, "no-verifier-scan");
  const { report, violations, clean } = await auditSwebenchRun({
    runDir: requiredStringFlag(parsed.flags, "run-dir"),
    errorDir: stringValueFlag(parsed.flags, "error-dir"),
    scanVerifierLogs,
    writeRetryLists: booleanFlag(parsed.flags, "write-retry-lists"),
    outDir: stringValueFlag(parsed.flags, "out-dir"),
    recheckListFile: stringValueFlag(parsed.flags, "recheck-list-file"),
    traceRerunListFile: stringValueFlag(parsed.flags, "trace-rerun-list-file"),
    reportFile: stringValueFlag(parsed.flags, "report-file"),
  });
  process.stdout.write(`${JSON.stringify({ clean, violations, report }, null, 2)}\n`);
  if (booleanFlag(parsed.flags, "require-clean") && !clean) {
    process.stderr.write(`Run is NOT clean: ${violations.map((violation) => violation.code).join(", ")}\n`);
    process.exitCode = 1;
  }
}

if (isMainModule(import.meta.url)) {
  main().catch((error: unknown) => {
    console.error(error instanceof Error ? error.message : String(error));
    process.exitCode = 1;
  });
}

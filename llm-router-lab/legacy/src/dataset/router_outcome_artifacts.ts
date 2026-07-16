import { existsSync, readFileSync } from "node:fs";
import { join } from "node:path";
import { modelMatchKey, type RouterDatasetDecision } from "./router_sft_dataset.js";

interface StoredPathResult {
  pathId?: unknown;
  status?: unknown;
  test?: { passed?: unknown };
}

interface StoredGrade {
  kind?: unknown;
  gradedPassed?: unknown;
}

interface Verdict {
  passed: boolean;
  source: "grade" | "parsed_result";
}

export interface OutcomeArtifactStats {
  directGrades: number;
  parsedResultFallbacks: number;
  unavailable: number;
}

export class OfficialOutcomeReader {
  readonly stats: OutcomeArtifactStats = { directGrades: 0, parsedResultFallbacks: 0, unavailable: 0 };

  private readonly verdicts = new Map<string, Verdict | null>();
  private readonly paths = new Map<string, Map<string, StoredPathResult>>();

  collect(options: {
    sourceRunDir: string;
    sourceDecision: RouterDatasetDecision;
    verificationRunDirs?: readonly string[];
  }): Map<string, boolean[]> {
    const observations = new Map<string, boolean[]>();
    for (const candidate of options.sourceDecision.candidates) {
      const key = modelMatchKey(candidate.model);
      const attempts: boolean[] = [];
      const source = this.verdict(options.sourceRunDir, options.sourceDecision.taskId, candidate.pathId);
      if (source !== undefined) attempts.push(source);
      if (candidate.pathId !== "baseline") {
        for (const runDir of options.verificationRunDirs ?? []) {
          const verification = this.verdict(runDir, options.sourceDecision.taskId, candidate.pathId);
          if (verification !== undefined) attempts.push(verification);
        }
      }
      if (attempts.length > 0) observations.set(key, attempts);
    }
    return observations;
  }

  private verdict(runDir: string, taskId: string, pathId: string): boolean | undefined {
    const cacheKey = `${runDir}\0${taskId}\0${pathId}`;
    const cached = this.verdicts.get(cacheKey);
    if (cached !== undefined) return cached?.passed;

    const resultDir = join(runDir, "tasks", taskId, "result");
    const parsed = parsedVerdict(this.pathsFor(resultDir).get(pathId));
    const gradePath = join(resultDir, "debug", "paths", pathId, "test", "grade.json");
    let verdict: Verdict | undefined;
    if (existsSync(gradePath)) {
      const grade = JSON.parse(readFileSync(gradePath, "utf8")) as StoredGrade;
      if (grade.kind !== "sandbox_test_grade" || typeof grade.gradedPassed !== "boolean") {
        throw new Error(`Invalid official grade: ${gradePath}`);
      }
      if (parsed !== undefined && parsed !== grade.gradedPassed) {
        throw new Error(`Official grade disagrees with parsed result: ${gradePath}`);
      }
      verdict = { passed: grade.gradedPassed, source: "grade" };
      this.stats.directGrades += 1;
    } else if (parsed !== undefined) {
      verdict = { passed: parsed, source: "parsed_result" };
      this.stats.parsedResultFallbacks += 1;
    } else {
      this.stats.unavailable += 1;
    }
    this.verdicts.set(cacheKey, verdict ?? null);
    return verdict?.passed;
  }

  private pathsFor(resultDir: string): Map<string, StoredPathResult> {
    const cached = this.paths.get(resultDir);
    if (cached) return cached;
    const path = join(resultDir, "paths.jsonl");
    const rows = existsSync(path) ? readJsonl<StoredPathResult>(path) : [];
    const byId = new Map(
      rows.flatMap((row): Array<[string, StoredPathResult]> =>
        typeof row.pathId === "string" ? [[row.pathId, row]] : [],
      ),
    );
    this.paths.set(resultDir, byId);
    return byId;
  }
}

function parsedVerdict(row: StoredPathResult | undefined): boolean | undefined {
  return row?.status === "completed" && typeof row.test?.passed === "boolean" ? row.test.passed : undefined;
}

function readJsonl<T>(path: string): T[] {
  return readFileSync(path, "utf8").split("\n").filter((line) => line.trim()).map((line) => JSON.parse(line) as T);
}

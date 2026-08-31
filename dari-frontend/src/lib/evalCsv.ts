import type { EvalScoreInput } from "./auth";
import { isReasoningEffort, type ReasoningEffort } from "./reasoning";

const EVAL_SCORE_CSV_MAX_BYTES = 1_000_000;
export const EVAL_SCORE_CSV_MAX_BYTES_LABEL = "1 MB";
export const EVAL_SCORE_MAX_ROWS = 5_000;
const EVAL_SCORE_MODEL_ID_MAX_CHARS = 200;
const EVAL_SCORE_NOTES_MAX_CHARS = 2_000;

export type EvalCsvRouterModelCatalogEntry = {
  id: string;
  display_name: string;
  supported_thinking_levels?: ReasoningEffort[] | null;
};

export type EvalCsvMissingRouterModel = {
  id: string;
  displayName: string;
  thinkingLevels: ReasoningEffort[];
};

export async function readEvalScoreCsvFile(file: File): Promise<EvalScoreInput[]> {
  if (file.size > EVAL_SCORE_CSV_MAX_BYTES) {
    throw new Error(`CSV file must be ${EVAL_SCORE_CSV_MAX_BYTES_LABEL} or smaller.`);
  }
  return parseEvalScoreCsv(await file.text());
}

export function missingRouterModelsForScores(
  scores: readonly Pick<EvalScoreInput, "model_id" | "thinking_level">[],
  catalog: readonly EvalCsvRouterModelCatalogEntry[]
): EvalCsvMissingRouterModel[] {
  const scoreCoverage = new Map<string, Set<ReasoningEffort | null>>();
  for (const score of scores) {
    const modelId = normalizeEvalScoreModelId(score.model_id);
    if (!modelId) continue;
    const levels = scoreCoverage.get(modelId) ?? new Set();
    levels.add(score.thinking_level ?? null);
    scoreCoverage.set(modelId, levels);
  }

  const catalogModels = new Map<string, EvalCsvMissingRouterModel>();
  for (const model of catalog) {
    const modelId = normalizeEvalScoreModelId(model.id);
    if (!modelId) continue;
    const existing = catalogModels.get(modelId);
    const thinkingLevels = new Set(existing?.thinkingLevels ?? []);
    for (const level of model.supported_thinking_levels ?? []) {
      thinkingLevels.add(level);
    }
    catalogModels.set(modelId, {
      id: modelId,
      displayName: existing?.displayName ?? displayNameForRouterModel(model),
      thinkingLevels: [...thinkingLevels],
    });
  }

  return [...catalogModels.values()].flatMap((model) => {
    const coveredLevels = scoreCoverage.get(model.id);
    if (coveredLevels?.has(null)) return [];
    const missingLevels = model.thinkingLevels.filter(
      (level) => !coveredLevels?.has(level)
    );
    if (model.thinkingLevels.length > 0 && missingLevels.length === 0) return [];
    if (model.thinkingLevels.length === 0 && coveredLevels) return [];
    return [{ ...model, thinkingLevels: missingLevels }];
  });
}

export function normalizeEvalScoreModelId(modelId: string): string {
  return modelId.trim();
}

export function parseEvalScoreCsv(source: string): EvalScoreInput[] {
  const records = parseCsvRecords(source);
  if (records.length === 0) {
    throw new Error("CSV must include model_id and score columns.");
  }
  const headers = [...records[0]];
  if (headers.length > 0) headers[0] = headers[0].replace(/^\uFEFF/, "");
  const hasBaseHeaders = headers[0] === "model_id" && headers[1] === "score";
  const thinkingIndex = headers.indexOf("thinking_level");
  const notesIndex = headers.indexOf("notes");
  const allowedHeaders = ["model_id", "score", "thinking_level", "notes"];
  const hasExactHeaders =
    hasBaseHeaders &&
    headers.length >= 2 &&
    headers.length <= 4 &&
    headers.every((header) => allowedHeaders.includes(header)) &&
    new Set(headers).size === headers.length &&
    (thinkingIndex === -1 || thinkingIndex >= 2) &&
    (notesIndex === -1 || notesIndex >= 2);
  if (!hasExactHeaders) {
    throw new Error(
      "CSV header must be model_id,score with optional thinking_level and notes columns."
    );
  }
  const modelIndex = 0;
  const scoreIndex = 1;

  const scores: EvalScoreInput[] = [];
  const seenScoreKeys = new Set<string>();
  for (const [offset, record] of records.slice(1).entries()) {
    if (record.every((cell) => cell.trim() === "")) continue;
    const rowNumber = offset + 2;
    const modelId = normalizeEvalScoreModelId(record[modelIndex] ?? "");
    const rawScore = (record[scoreIndex] ?? "").trim().replace(/%$/, "").trim();
    const score = Number(rawScore);
    if (!modelId) throw new Error(`CSV row ${rowNumber} is missing model_id.`);
    if (modelId.length > EVAL_SCORE_MODEL_ID_MAX_CHARS) {
      throw new Error(
        `CSV row ${rowNumber} model_id must be ${EVAL_SCORE_MODEL_ID_MAX_CHARS} characters or fewer.`
      );
    }
    if (rawScore === "" || !Number.isFinite(score)) {
      throw new Error(`CSV row ${rowNumber} has an invalid score for ${modelId}.`);
    }
    const thinkingLevel =
      thinkingIndex === -1
        ? null
        : parseThinkingLevel((record[thinkingIndex] ?? "").trim(), rowNumber);
    const scoreKey = `${modelId}\u0000${thinkingLevel ?? ""}`;
    if (seenScoreKeys.has(scoreKey)) {
      const suffix = thinkingLevel ? ` at thinking_level ${thinkingLevel}` : "";
      throw new Error(
        `CSV row ${rowNumber} includes more than one score row for ${modelId}${suffix}.`
      );
    }
    const notes = notesIndex === -1 ? null : (record[notesIndex] ?? "").trim() || null;
    if (notes && notes.length > EVAL_SCORE_NOTES_MAX_CHARS) {
      throw new Error(
        `CSV row ${rowNumber} notes must be ${EVAL_SCORE_NOTES_MAX_CHARS} characters or fewer.`
      );
    }
    scores.push({
      model_id: modelId,
      score,
      notes,
      ...(thinkingLevel ? { thinking_level: thinkingLevel } : {}),
    });
    seenScoreKeys.add(scoreKey);
  }
  if (scores.length > EVAL_SCORE_MAX_ROWS) {
    throw new Error(`CSV can contain at most ${EVAL_SCORE_MAX_ROWS} score rows.`);
  }
  return scores;
}

function parseThinkingLevel(value: string, rowNumber: number): EvalScoreInput["thinking_level"] | null {
  if (!value) return null;
  const normalized = value.toLowerCase();
  if (isReasoningEffort(normalized)) {
    return normalized;
  }
  throw new Error(
    `CSV row ${rowNumber} has unsupported thinking_level ${value}. Use off, minimal, low, medium, high, xhigh, or max.`
  );
}

function displayNameForRouterModel(model: EvalCsvRouterModelCatalogEntry): string {
  const displayName = model.display_name.trim();
  if (displayName) return displayName;
  return normalizeEvalScoreModelId(model.id);
}

function parseCsvRecords(source: string): string[][] {
  const records: string[][] = [];
  let record: string[] = [];
  let field = "";
  let quoted = false;
  let afterClosingQuote = false;

  for (let index = 0; index < source.length; index += 1) {
    const char = source[index];
    if (quoted) {
      if (char === '"' && source[index + 1] === '"') {
        field += '"';
        index += 1;
      } else if (char === '"') {
        quoted = false;
        afterClosingQuote = true;
      } else {
        field += char;
      }
      continue;
    }

    if (afterClosingQuote) {
      if (char === ",") {
        record.push(field);
        field = "";
        afterClosingQuote = false;
      } else if (char === "\n") {
        record.push(field);
        records.push(record);
        record = [];
        field = "";
        afterClosingQuote = false;
      } else if (char !== "\r" && char !== " " && char !== "\t") {
        throw new Error("CSV has unexpected characters after a quoted field.");
      }
      continue;
    }

    if (char === '"') {
      if (field.trim() !== "") {
        throw new Error("CSV has an unexpected quote in an unquoted field.");
      }
      field = "";
      quoted = true;
    } else if (char === ",") {
      record.push(field);
      field = "";
    } else if (char === "\n") {
      record.push(field);
      records.push(record);
      record = [];
      field = "";
    } else if (char !== "\r") {
      field += char;
    }
  }

  if (quoted) throw new Error("CSV has an unterminated quoted field.");
  if (field !== "" || record.length > 0) {
    record.push(field);
    records.push(record);
  }
  return records.filter((item) => item.some((cell) => cell.trim() !== ""));
}

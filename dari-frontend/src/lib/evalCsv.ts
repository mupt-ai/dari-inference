import type { EvalScoreInput } from "@/lib/auth";

export const EVAL_SCORE_CSV_MAX_BYTES = 1_000_000;
export const EVAL_SCORE_MAX_ROWS = 5_000;
export const EVAL_SCORE_MODEL_ID_MAX_CHARS = 200;
export const EVAL_SCORE_NOTES_MAX_CHARS = 2_000;

export async function readEvalScoreCsvFile(file: File): Promise<EvalScoreInput[]> {
  if (file.size > EVAL_SCORE_CSV_MAX_BYTES) {
    throw new Error("CSV file must be 1 MB or smaller.");
  }
  return parseEvalScoreCsv(await file.text());
}

export function parseEvalScoreCsv(source: string): EvalScoreInput[] {
  const records = parseCsvRecords(source);
  if (records.length === 0) {
    throw new Error("CSV must include model_id and score columns.");
  }
  const headers = records[0].map(normalizeHeader);
  const modelIndex = headers.indexOf("model_id");
  const scoreIndex = firstHeaderIndex(headers, ["score", "eval_result"]);
  const notesIndex = firstHeaderIndex(headers, ["notes", "eval_description"]);
  if (modelIndex === -1 || scoreIndex === -1) {
    throw new Error("CSV must include model_id and score columns.");
  }

  const scores: EvalScoreInput[] = [];
  const seenModelIds = new Set<string>();
  for (const [offset, record] of records.slice(1).entries()) {
    if (record.every((cell) => cell.trim() === "")) continue;
    const rowNumber = offset + 2;
    const modelId = (record[modelIndex] ?? "").trim();
    const rawScore = (record[scoreIndex] ?? "").trim().replace(/%$/, "").trim();
    const score = Number(rawScore);
    if (!modelId) throw new Error(`CSV row ${rowNumber} is missing model_id.`);
    if (modelId.length > EVAL_SCORE_MODEL_ID_MAX_CHARS) {
      throw new Error(
        `CSV row ${rowNumber} model_id must be ${EVAL_SCORE_MODEL_ID_MAX_CHARS} characters or fewer.`
      );
    }
    if (seenModelIds.has(modelId)) {
      throw new Error(
        `CSV row ${rowNumber} includes more than one score row for ${modelId}.`
      );
    }
    if (rawScore === "" || !Number.isFinite(score)) {
      throw new Error(`CSV row ${rowNumber} has an invalid score for ${modelId}.`);
    }
    const notes = notesIndex === -1 ? null : (record[notesIndex] ?? "").trim() || null;
    if (notes && notes.length > EVAL_SCORE_NOTES_MAX_CHARS) {
      throw new Error(
        `CSV row ${rowNumber} notes must be ${EVAL_SCORE_NOTES_MAX_CHARS} characters or fewer.`
      );
    }
    scores.push({ model_id: modelId, score, notes });
    seenModelIds.add(modelId);
  }
  if (scores.length > EVAL_SCORE_MAX_ROWS) {
    throw new Error(`CSV can contain at most ${EVAL_SCORE_MAX_ROWS} score rows.`);
  }
  return scores;
}

function normalizeHeader(header: string): string {
  return header
    .replace(/^\uFEFF/, "")
    .trim()
    .toLowerCase()
    .replace(/[\s-]+/g, "_");
}

function firstHeaderIndex(headers: string[], names: string[]): number {
  for (const name of names) {
    const index = headers.indexOf(name);
    if (index !== -1) return index;
  }
  return -1;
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

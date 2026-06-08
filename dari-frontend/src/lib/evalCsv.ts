import type { EvalScoreInput } from "@/lib/auth";

export const EVAL_SCORE_CSV_MAX_BYTES = 1_000_000;
export const EVAL_SCORE_MAX_ROWS = 5_000;

export async function readEvalScoreCsvFile(file: File): Promise<EvalScoreInput[]> {
  if (file.size > EVAL_SCORE_CSV_MAX_BYTES) {
    throw new Error("CSV file must be 1 MB or smaller.");
  }
  return parseEvalScoreCsv(await file.text());
}

export function parseEvalScoreCsv(source: string): EvalScoreInput[] {
  const records = parseCsvRecords(source);
  if (records.length === 0) return [];
  const headers = records[0].map((header) =>
    header.replace(/^\uFEFF/, "").trim().toLowerCase()
  );
  const modelIndex = headers.indexOf("model_id");
  const scoreIndex = firstHeaderIndex(headers, ["score", "eval_result"]);
  const notesIndex = firstHeaderIndex(headers, ["notes", "eval_description"]);
  if (modelIndex === -1 || scoreIndex === -1) {
    throw new Error("CSV must include model_id and score columns.");
  }

  const scores: EvalScoreInput[] = [];
  for (const record of records.slice(1)) {
    if (record.every((cell) => cell.trim() === "")) continue;
    const modelId = (record[modelIndex] ?? "").trim();
    const rawScore = (record[scoreIndex] ?? "").trim().replace(/%$/, "").trim();
    const score = Number(rawScore);
    if (!modelId) throw new Error("Every CSV row must include model_id.");
    if (rawScore === "" || !Number.isFinite(score)) {
      throw new Error(`Invalid score for ${modelId}.`);
    }
    const notes = notesIndex === -1 ? null : (record[notesIndex] ?? "").trim() || null;
    scores.push({ model_id: modelId, score, notes });
  }
  if (scores.length > EVAL_SCORE_MAX_ROWS) {
    throw new Error(`CSV can contain at most ${EVAL_SCORE_MAX_ROWS} score rows.`);
  }
  return scores;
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

  for (let index = 0; index < source.length; index += 1) {
    const char = source[index];
    if (quoted) {
      if (char === '"' && source[index + 1] === '"') {
        field += '"';
        index += 1;
      } else if (char === '"') {
        quoted = false;
      } else {
        field += char;
      }
      continue;
    }

    if (char === '"') {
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

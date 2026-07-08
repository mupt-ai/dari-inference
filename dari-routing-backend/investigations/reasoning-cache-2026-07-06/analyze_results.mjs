import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const resultsDir = path.join(__dirname, "results");

const paths =
  process.argv.slice(2).length > 0
    ? process.argv.slice(2)
    : fs
        .readdirSync(resultsDir)
        .filter((name) => name.endsWith(".jsonl"))
        .map((name) => path.join(resultsDir, name));

const rows = paths.flatMap((filePath) => readRows(filePath));
const callRows = rows.filter((row) => row.type === "call");

const byModel = groupBy(callRows, (row) => row.model_id);

for (const [modelId, modelRows] of byModel) {
  const first = modelRows[0];
  console.log(`## ${modelId}`);
  console.log("");
  console.log(`Provider/native: ${first.provider} / ${first.native_model}`);
  console.log(`Calls: ${modelRows.length}`);
  console.log(`Errors: ${modelRows.filter((row) => row.status < 200 || row.status >= 300 || row.error).length}`);
  console.log("");
  console.log("| Variant | Calls | Hits | Max Hit Tokens | Max Write Tokens | Input Tokens | Output Tokens | Reasoning Tokens |");
  console.log("| --- | ---: | ---: | ---: | ---: | --- | --- | --- |");
  for (const [variant, variantRows] of groupBy(modelRows, (row) => row.variant)) {
    console.log(
      `| ${variant} | ${variantRows.length} | ${variantRows.filter((row) => (row.cache_hit_tokens ?? 0) > 0).length} | ${maxNumber(variantRows, "cache_hit_tokens")} | ${maxNumber(variantRows, "cache_write_tokens")} | ${range(variantRows, "input_tokens")} | ${range(variantRows, "output_tokens")} | ${range(variantRows, "reasoning_tokens")} |`
    );
  }
  console.log("");
  console.log("| Sequence | Steps |");
  console.log("| --- | --- |");
  for (const [sequence, sequenceRows] of groupBy(modelRows, (row) => row.sequence_name)) {
    const steps = sequenceRows
      .sort((a, b) => a.sequence_step - b.sequence_step)
      .map((row) => {
        const hit = row.cache_hit_tokens ?? row.cache_read_input_tokens ?? 0;
        const write = row.cache_write_tokens ?? 0;
        const err = row.error ? ` error=${JSON.stringify(row.error).slice(0, 120)}` : "";
        return `${row.sequence_step}:${row.variant} hit=${hit} write=${write} in=${row.input_tokens ?? "?"} out=${row.output_tokens ?? "?"} think=${row.reasoning_tokens ?? "?"}${err}`;
      })
      .join("<br>");
    console.log(`| ${sequence} | ${steps} |`);
  }
  console.log("");
}

function readRows(filePath) {
  return fs
    .readFileSync(filePath, "utf8")
    .split("\n")
    .filter(Boolean)
    .map((line) => ({ ...JSON.parse(line), source_file: filePath }));
}

function groupBy(items, keyFn) {
  const groups = new Map();
  for (const item of items) {
    const key = keyFn(item);
    if (!groups.has(key)) groups.set(key, []);
    groups.get(key).push(item);
  }
  return groups;
}

function maxNumber(rows, key) {
  const values = rows.map((row) => row[key]).filter((value) => typeof value === "number");
  return values.length > 0 ? Math.max(...values) : "";
}

function range(rows, key) {
  const values = rows.map((row) => row[key]).filter((value) => typeof value === "number");
  if (values.length === 0) return "";
  const min = Math.min(...values);
  const max = Math.max(...values);
  return min === max ? String(min) : `${min}-${max}`;
}

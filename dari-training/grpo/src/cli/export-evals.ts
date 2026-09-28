#!/usr/bin/env node

// bun run export-evals -- --resolve resolve.json --out grpo/evals/coding.json [--ids a,b,c]
//
// Starts an evals file from the public eval catalog carried by a frozen router
// resolve. The output is plain, raw scores with descriptions; edit it freely.
import { readFile, writeFile } from "node:fs/promises";

import type { EvalFileEntry } from "../evals.js";
import { parseEvalsFile } from "../evals.js";
import {
  assertKnownFlags,
  parseCli,
  requiredStringFlag,
  stringListFlag,
} from "./args.js";
import { isMainModule } from "./main-module.js";

interface CatalogCard {
  id: string;
  name: string;
  description: string;
  min_score: number;
  max_score: number;
  scores: Array<{ model_id: string; thinking_level: string | null; score: number }>;
}

export async function main(argv: string[]): Promise<void> {
  const { flags } = parseCli(["export-evals", ...argv]);
  assertKnownFlags(flags, ["resolve", "out", "ids"], "export-evals");
  const resolvePath = requiredStringFlag(flags, "resolve");
  const resolved = JSON.parse(await readFile(resolvePath, "utf8")) as {
    public_eval_catalog?: CatalogCard[] | null;
  };
  const catalog = resolved.public_eval_catalog;
  if (!Array.isArray(catalog)) throw new Error(`${resolvePath} has no public_eval_catalog`);
  const ids = stringListFlag(flags, "ids");
  const missing = ids.filter((id) => !catalog.some((card) => card.id === id));
  if (missing.length > 0) throw new Error(`Catalog has no evals ${missing.join(", ")}`);
  const entries = (ids.length === 0 ? catalog : ids.map((id) => catalog.find((card) => card.id === id)!))
    .filter((card) => card.scores.length > 0)
    .map(evalFileEntry);
  // Round-trips through the parser so the exported file is known to load.
  parseEvalsFile(entries);
  const out = requiredStringFlag(flags, "out");
  await writeFile(out, `${JSON.stringify(entries, null, 2)}\n`);
  process.stdout.write(`Wrote ${entries.length} evals to ${out}\n`);
}

function evalFileEntry(card: CatalogCard): EvalFileEntry {
  return {
    name: card.name,
    description: card.description,
    min: card.min_score,
    max: card.max_score,
    scores: Object.fromEntries(
      card.scores.map((score) => [
        score.thinking_level === null ? score.model_id : `${score.model_id}:${score.thinking_level}`,
        score.score,
      ]),
    ),
  };
}

if (isMainModule(import.meta.url)) {
  main(process.argv.slice(2)).catch((error) => {
    process.stderr.write(`${error instanceof Error ? error.message : String(error)}\n`);
    process.exit(1);
  });
}

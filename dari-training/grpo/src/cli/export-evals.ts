#!/usr/bin/env node

// bun run export-evals -- --resolve resolve.json --out grpo/evals/coding.json [--ids a,b,c]
//
// Starts an evals file from the public eval catalog carried by a frozen router
// resolve. The output is plain, raw scores with descriptions; edit it freely.
import { readFile, writeFile } from "node:fs/promises";

import type { EvalFileEntry } from "../evals.js";
import { evalIdForName, parseEvalsFile } from "../evals.js";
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
  source_name: string;
  description: string;
  min_score: number;
  max_score: number;
  scores: Array<{
    model_id: string;
    thinking_level: string | null;
    score: number;
    cost_per_task_usd?: number | null;
  }>;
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
  const cards = (ids.length === 0 ? catalog : ids.map((id) => catalog.find((card) => card.id === id)!))
    .filter((card) => card.scores.length > 0);
  // Two sources can publish the same benchmark (GPQA Diamond from Artificial
  // Analysis and Vals AI); their scores differ, so each keeps its own entry.
  const idCounts = new Map<string, number>();
  for (const card of cards) {
    const id = evalIdForName(card.name);
    idCounts.set(id, (idCounts.get(id) ?? 0) + 1);
  }
  const entries = cards.map((card) =>
    evalFileEntry(
      idCounts.get(evalIdForName(card.name))! > 1
        ? { ...card, name: `${card.name} (${card.source_name})` }
        : card,
    ),
  );
  // Round-trips through the parser so the exported file is known to load.
  parseEvalsFile(entries);
  const out = requiredStringFlag(flags, "out");
  await writeFile(out, `${JSON.stringify(entries, null, 2)}\n`);
  process.stdout.write(`Wrote ${entries.length} evals to ${out}\n`);
}

function evalFileEntry(card: CatalogCard): EvalFileEntry {
  const key = (score: CatalogCard["scores"][number]) =>
    score.thinking_level === null ? score.model_id : `${score.model_id}:${score.thinking_level}`;
  const costs = card.scores.flatMap((score) =>
    typeof score.cost_per_task_usd === "number" && score.cost_per_task_usd > 0
      ? [[key(score), score.cost_per_task_usd] as const]
      : [],
  );
  return {
    name: card.name,
    description: card.description,
    min: card.min_score,
    max: card.max_score,
    scores: Object.fromEntries(card.scores.map((score) => [key(score), score.score])),
    ...(costs.length === 0 ? {} : { costs: Object.fromEntries(costs) }),
  };
}

if (isMainModule(import.meta.url)) {
  main(process.argv.slice(2)).catch((error) => {
    process.stderr.write(`${error instanceof Error ? error.message : String(error)}\n`);
    process.exit(1);
  });
}

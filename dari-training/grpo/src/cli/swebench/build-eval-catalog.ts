#!/usr/bin/env node

// Builds the frozen union public-eval catalog for a multi-candidate-set GRPO
// run: one canonical card per card id with the union of every set's score
// rows. See unionCatalog.ts for the merge rules; conflicts are errors.
import { createHash } from "node:crypto";
import { readFile, writeFile } from "node:fs/promises";
import { basename } from "node:path";

import { buildUnionEvalCatalog } from "../../orchestration/unionCatalog.js";
import type { JsonObject } from "../../types.js";
import { assertKnownFlags, parseCli, requiredStringFlag } from "../args.js";
import { isMainModule } from "../main-module.js";

const BUILD_EVAL_CATALOG_FLAGS = ["candidate-sets", "out"];

export async function main(argv: string[]): Promise<void> {
  const { flags } = parseCli(["build-eval-catalog", ...argv]);
  assertKnownFlags(flags, BUILD_EVAL_CATALOG_FLAGS, "build-eval-catalog");
  const paths = requiredStringFlag(flags, "candidate-sets")
    .split(",")
    .map((entry) => entry.trim())
    .filter(Boolean);
  if (paths.length < 2) {
    throw new Error("--candidate-sets needs at least two comma-separated resolve files");
  }
  const outPath = requiredStringFlag(flags, "out");

  const sources = await Promise.all(
    paths.map(async (path) => {
      const resolve = JSON.parse(await readFile(path, "utf8")) as JsonObject;
      const catalog = resolve["public_eval_catalog"];
      if (!Array.isArray(catalog)) {
        throw new Error(`${path} has no public_eval_catalog array`);
      }
      return {
        key: basename(path).replace(/\.[^.]*$/, ""),
        catalog: catalog as JsonObject[],
      };
    }),
  );

  const union = buildUnionEvalCatalog(sources);
  const bytes = `${JSON.stringify(union, null, 2)}\n`;
  await writeFile(outPath, bytes);

  const rowCount = union.reduce(
    (total, card) => total + (card["scores"] as JsonObject[]).length,
    0,
  );
  process.stdout.write(
    `${JSON.stringify(
      {
        out: outPath,
        sha256: createHash("sha256").update(bytes).digest("hex"),
        cardCount: union.length,
        scoreRowCount: rowCount,
        sources: sources.map((source) => source.key),
      },
      null,
      2,
    )}\n`,
  );
}

if (isMainModule(import.meta.url)) {
  main(process.argv.slice(2)).catch((error) => {
    process.stderr.write(`${error instanceof Error ? error.stack ?? error.message : String(error)}\n`);
    process.exit(1);
  });
}

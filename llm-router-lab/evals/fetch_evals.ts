// Pulls raw benchmark scores from Artificial Analysis
// (https://artificialanalysis.ai/api-reference) into the evals file consumed
// by dataset:router-sft. Every AA eval field with a value for all mapped
// configs is included — no curated list. Fields on a 0-100 scale are
// normalized to 0-1. The fetch is deterministic; the dataset builder applies
// per-row metric subsets and error-bar jitter at export time.
//
//   AA_API_KEY=aa_... bun evals/fetch_evals.ts list --configs evals/config_sources.sample.json
//   AA_API_KEY=aa_... bun evals/fetch_evals.ts --configs evals/config_sources.sample.json --out evals/evals.aa.json
//   AA_API_KEY=aa_... bun evals/fetch_evals.ts --configs ... --metrics terminalbench_hard,gpqa --out evals/evals.aa.json
//   bun evals/fetch_evals.ts --configs ... --input aa_models.json --out evals/evals.aa.json
//
import { readFileSync, writeFileSync } from "node:fs";
import { resolve } from "node:path";
import { fileURLToPath } from "node:url";
import { parseCli, requiredStringFlag, stringFlag, stringListFlag, assertKnownFlags, type Flags } from "../src/cli/args.js";

// The --configs file maps provider/model:thinkingLevel ids to Artificial
// Analysis slugs, optionally discounting a config by the ratio of two other
// slugs' scores (for efforts AA never measured), and optionally describing
// metrics for router prompts (the AA API returns only keys and numbers).
// See evals/config_sources.sample.json.
interface ConfigSource {
  slug: string;
  discountRatio?: { numerator: string; denominator: string };
}

interface ConfigFile {
  sources: Record<string, ConfigSource>;
  metricDescriptions: Record<string, string>;
}

function loadConfigSources(path: string): ConfigFile {
  const raw = JSON.parse(readFileSync(path, "utf8")) as { configs?: unknown; metricDescriptions?: unknown };
  if (typeof raw.configs !== "object" || raw.configs === null || Array.isArray(raw.configs)) {
    throw new Error(`${path} must have a "configs" object (see evals/config_sources.sample.json)`);
  }
  const sources: Record<string, ConfigSource> = {};
  for (const [configId, sourceRaw] of Object.entries(raw.configs)) {
    const source = sourceRaw as Partial<ConfigSource>;
    if (typeof source?.slug !== "string" || source.slug.length === 0) {
      throw new Error(`Config "${configId}" in ${path} needs a "slug" string`);
    }
    if (source.discountRatio !== undefined) {
      const { numerator, denominator } = source.discountRatio;
      if (typeof numerator !== "string" || typeof denominator !== "string") {
        throw new Error(`Config "${configId}" discountRatio needs "numerator" and "denominator" slug strings`);
      }
    }
    sources[configId] = { slug: source.slug, ...(source.discountRatio ? { discountRatio: source.discountRatio } : {}) };
  }
  if (Object.keys(sources).length === 0) throw new Error(`${path} has no configs`);
  const metricDescriptions: Record<string, string> = {};
  if (raw.metricDescriptions !== undefined) {
    if (typeof raw.metricDescriptions !== "object" || raw.metricDescriptions === null || Array.isArray(raw.metricDescriptions)) {
      throw new Error(`${path} "metricDescriptions" must be an object mapping metric keys to strings`);
    }
    for (const [key, description] of Object.entries(raw.metricDescriptions)) {
      if (typeof description !== "string" || description.trim().length === 0) {
        throw new Error(`${path} metricDescriptions["${key}"] must be a non-empty string`);
      }
      metricDescriptions[key] = description.trim();
    }
  }
  return { sources, metricDescriptions };
}

const AA_URL = "https://artificialanalysis.ai/api/v2/data/llms/models";

const ALLOWED_FLAGS = ["out", "input", "metrics", "configs"] as const;

interface AaModel {
  slug: string;
  name: string;
  evaluations: Record<string, number | null> | null;
}

interface DiscoveredMetric {
  key: string;
  coverage: number;
  normalized: boolean;
  scores: Record<string, number>;
}

async function loadAaModels(inputPath: string | undefined): Promise<Map<string, AaModel>> {
  let payload: { data?: AaModel[] } | AaModel[];
  if (inputPath !== undefined) {
    payload = JSON.parse(readFileSync(inputPath, "utf8")) as { data?: AaModel[] };
  } else {
    const apiKey = process.env["AA_API_KEY"];
    if (!apiKey) throw new Error("Set AA_API_KEY or pass --input <cached-response.json>");
    const response = await fetch(AA_URL, { headers: { "x-api-key": apiKey } });
    if (!response.ok) throw new Error(`Artificial Analysis API returned ${response.status} ${response.statusText}`);
    payload = (await response.json()) as { data?: AaModel[] };
  }
  const models = Array.isArray(payload) ? payload : payload.data;
  if (!Array.isArray(models)) throw new Error("Unexpected Artificial Analysis response shape (no data array)");
  return new Map(models.map((model) => [model.slug, model]));
}

function metricValue(models: Map<string, AaModel>, slug: string, metricKey: string): number | undefined {
  const model = models.get(slug);
  if (!model) throw new Error(`Artificial Analysis has no model with slug "${slug}"`);
  const value = model.evaluations?.[metricKey];
  return typeof value === "number" ? value : undefined;
}

// Resolves one config's score, applying the discount ratio where mapped.
// Undefined when any input value is missing.
function configScore(
  models: Map<string, AaModel>,
  source: ConfigSource,
  metricKey: string,
): number | undefined {
  const value = metricValue(models, source.slug, metricKey);
  if (value === undefined) return undefined;
  if (!source.discountRatio) return value;
  const numerator = metricValue(models, source.discountRatio.numerator, metricKey);
  const denominator = metricValue(models, source.discountRatio.denominator, metricKey);
  if (numerator === undefined || denominator === undefined || denominator === 0) return undefined;
  return (value * numerator) / denominator;
}

// Every AA eval field, scored against the mapped configs. Fields whose
// values exceed 1 are treated as 0-100 scales and normalized.
function discoverMetrics(models: Map<string, AaModel>, configSources: Record<string, ConfigSource>): DiscoveredMetric[] {
  const configs = Object.entries(configSources);
  const fields = new Set<string>();
  for (const [, source] of configs) {
    for (const key of Object.keys(models.get(source.slug)?.evaluations ?? {})) fields.add(key);
  }
  return [...fields].sort().map((key) => {
    // Detect the 0-100 scale from raw slug values, not discounted ones: a
    // discount ratio can nudge a 0-1 fraction slightly past 1, which must
    // not shrink the whole metric by two orders of magnitude. AA's 0-100
    // indices sit far above 2; fractions never reach it.
    const rawValues = configs
      .map(([, source]) => metricValue(models, source.slug, key))
      .filter((value): value is number => value !== undefined);
    const normalized = rawValues.some((value) => value > 2);
    const scale = normalized ? 100 : 1;
    const scores: Record<string, number> = {};
    for (const [configId, source] of configs) {
      const value = configScore(models, source, key);
      if (value !== undefined) scores[configId] = Math.min(1, Math.max(0, value / scale));
    }
    return { key, coverage: Object.keys(scores).length, normalized, scores };
  });
}

function describeMetric(metric: DiscoveredMetric, customDescription: string | undefined): string {
  if (customDescription !== undefined) return customDescription;
  const scale = metric.normalized ? "0-100 score reported by Artificial Analysis, normalized to 0-1" : "0-1 score reported by Artificial Analysis";
  return `${metric.key} (${scale}, higher is better)`;
}

function listMetrics(metrics: DiscoveredMetric[], configCount: number, metricDescriptions: Record<string, string>): void {
  console.log(`${"metric".padEnd(38)} ${"coverage".padEnd(9)} ${"range".padEnd(14)} status`);
  for (const metric of metrics) {
    const values = Object.values(metric.scores);
    const range = values.length === 0 ? "-" : `${Math.min(...values).toFixed(3)}..${Math.max(...values).toFixed(3)}`;
    const status =
      metric.coverage < configCount ? `excluded (missing ${configCount - metric.coverage} configs)` : metric.normalized ? "included (normalized from 0-100)" : "included";
    const described = metric.key in metricDescriptions ? "" : metric.coverage === configCount ? "  [no description]" : "";
    console.log(`${metric.key.padEnd(38)} ${metric.coverage}/${configCount}${" ".repeat(6)} ${range.padEnd(14)} ${status}${described}`);
  }
}

async function main(argv: string[]): Promise<void> {
  const { flags, positionals } = parseCli(["fetch-evals", ...argv]);
  assertKnownFlags(flags, ALLOWED_FLAGS, "fetch-evals");

  const configFile = loadConfigSources(requiredStringFlag(flags, "configs"));
  const configSources = configFile.sources;
  const configCount = Object.keys(configSources).length;
  const models = await loadAaModels(stringFlag(flags, "input"));
  const discovered = discoverMetrics(models, configSources);

  const knownKeys = new Set(discovered.map((metric) => metric.key));
  const unknownDescriptions = Object.keys(configFile.metricDescriptions).filter((key) => !knownKeys.has(key));
  if (unknownDescriptions.length > 0) {
    throw new Error(`metricDescriptions keys match no AA eval field (typo?): ${unknownDescriptions.join(", ")}`);
  }

  if (positionals[0] === "list") {
    listMetrics(discovered, configCount, configFile.metricDescriptions);
    return;
  }
  if (positionals.length > 0) throw new Error(`Unknown command "${positionals[0]}" (expected \`list\` or no command)`);

  const outPath = requiredStringFlag(flags, "out");
  const covered = discovered.filter((metric) => metric.coverage === configCount);
  const requested = requestedKeys(flags);
  const selected =
    requested === undefined
      ? covered
      : requested.map((key) => {
          const metric = covered.find((candidate) => candidate.key === key);
          if (!metric) {
            throw new Error(
              `"${key}" is not available for all configs. Fully covered metrics: ${covered.map((candidate) => candidate.key).join(", ")}`,
            );
          }
          return metric;
        });
  if (selected.length === 0) throw new Error("No metric has values for every mapped config");

  const metrics = selected.map((metric) => ({
    key: metric.key,
    description: describeMetric(metric, configFile.metricDescriptions[metric.key]),
    scores: metric.scores,
  }));

  const output = {
    metrics,
    meta: {
      source: "artificialanalysis.ai /v2/data/llms/models",
      fetchedAt: new Date().toISOString(),
    },
  };
  writeFileSync(outPath, JSON.stringify(output, null, 2) + "\n", "utf8");

  for (const metric of metrics) {
    console.log(`${metric.key}:`);
    for (const [configId, score] of Object.entries(metric.scores).sort((a, b) => a[1] - b[1])) {
      console.log(`  ${score.toFixed(3)} ${configId}`);
    }
  }
  console.log(`wrote ${outPath}`);
}

function requestedKeys(flags: Flags): string[] | undefined {
  const keys = stringListFlag(flags, "metrics");
  return keys.length === 0 ? undefined : keys;
}

if (process.argv[1] !== undefined && fileURLToPath(import.meta.url) === resolve(process.argv[1])) {
  await main(process.argv.slice(2));
}

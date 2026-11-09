/**
 * The benchmarks on the home page: SelfBench releases, read live from selfbench.dev's public API
 * (live.ts), with a bundled copy of each (snapshot.json) to draw before the answer comes and
 * whenever it doesn't. `bun run sync:benchmarks` refreshes the copy.
 *
 * SOURCES chooses what is shown and what each headline compares Dari with. The numbers are never
 * written here: both the live answer and the bundled copy go through `benchmarkOf`.
 */
import snapshot from "./snapshot.json";

export type Setting = {
  id: string;
  label: string;
  /** The reasoning level, drawn faint after the label. */
  note?: string;
  vendor: string;
  harness?: string;
  /** Percent of tasks passed. */
  accuracy: number;
  costPerTask: number;
};

export type Benchmark = {
  id: string;
  /** A repository's own merged pull requests, several repositories' together, or a public benchmark. */
  kind: Source["kind"];
  title: string;
  avatar: string;
  tasks: number;
  /** The benchmark's page on SelfBench. */
  source: string;
  /** The Dari Router's setting. */
  dari: string;
  /** The setting the headline compares it with, when there is one and the release has it. */
  compareTo?: string;
  settings: Setting[];
};

export const SELFBENCH = "https://selfbench.dev";
/** Whose releases the page shows: a repository's page may carry other publishers' lines too. */
const PUBLISHER = "mupt-ai";
/** The Dari Router's setting on every release. */
const DARI = "dari/routing|pi|default";

export type Source = {
  id: string;
  kind: "repository" | "group" | "benchmark";
  /** Its results page on selfbench.dev, which is also its path under /api/public. */
  path: string;
  /** Its name on the page, where the release's own would not read well. */
  title?: string;
  /** Its mark, where the release carries none. */
  avatar?: string;
  /** The setting the headline compares Dari with; without one, the headline is Dari's own result. */
  compareTo?: string;
};

export const SOURCES: Source[] = [
  // The group is "Next.js Framework Work" on the site, which is too long for its card here.
  { id: "next-js", kind: "group", path: "groups/mupt-ai/next-js-work", title: "Next.js Work", compareTo: "claude-opus-5-5|claude-code|high" },
  { id: "pi", kind: "repository", path: "earendil-works/pi", compareTo: "custom/shift-1|codex|default" },
  {
    id: "terminal-bench",
    kind: "benchmark",
    path: "evals/terminal-bench/terminal-bench-2-1",
    title: "Terminal-Bench 2.1",
    avatar: "/benchmarks/terminal-bench.png",
    compareTo: "custom/switchyard|codex|default",
  },
  {
    id: "deep-swe",
    kind: "benchmark",
    path: "evals/datacurve/deep-swe-1-1",
    title: "DeepSWE 1.1",
    avatar: "/benchmarks/deep-swe.png",
    compareTo: "custom/shift-1|codex|default",
  },
];

/** Where a source's results are read from: selfbench.dev, or in development another copy of its API. */
const API = (import.meta.env.VITE_SELFBENCH_API as string | undefined) ?? SELFBENCH;
export const apiUrl = (source: Source) => `${API}/api/public/${source.kind === "group" ? source.path : `results/${source.path}`}`;

/** Custom endpoints carry the name they were typed in as; these are who runs them. */
const LABELS: Record<string, string> = {
  "custom/switchyard": "switchyard (Ramp/NVIDIA)",
  "custom/shift-1": "shift-1 (Applied Compute)",
  "custom/accounts/fireworks/routers/kimi-fast-latest": "kimi-fast-latest (Fireworks)",
};
const HARNESSES: Record<string, string> = { codex: "Codex", pi: "Pi", "claude-code": "Claude Code", opencode: "OpenCode" };

/** A setting as the API gives it: the fields the page reads. */
type RawSetting = {
  id: string;
  model: { name: string; label: string };
  harness: string;
  reasoningLevel?: string;
  custom?: boolean;
  accuracy: number;
  costPerTaskUsd?: number | null;
};
type RawRelease = { tasks: number; settings: RawSetting[] };
type RawLine = { release: RawRelease & { publisher: { login: string }; repository: { fullName: string; ownerAvatarUrl?: string } } };
type RawGroup = RawRelease & { name: string; logo?: string };

function note(level: string | undefined): string | undefined {
  if (!level || level === "default") return undefined;
  return level === "xhigh" ? "XHigh" : level[0].toUpperCase() + level.slice(1);
}

/** The vendor a model's name carries: its first part, or after a gateway's own name, its second. */
function vendor(raw: RawSetting): string {
  if (raw.custom) return "custom";
  const parts = raw.model.name.split("/");
  return parts.length > 2 ? parts[parts.length - 2] : parts[0];
}

function settingsOf(raw: RawSetting[]): Setting[] {
  // A model run on two harnesses names its harness, so its two points can be told apart.
  const harnesses = new Map<string, Set<string>>();
  for (const s of raw) harnesses.set(s.model.label, (harnesses.get(s.model.label) ?? new Set()).add(s.harness));
  return raw.map((s) => {
    const harness = HARNESSES[s.harness] ?? s.harness;
    const label = LABELS[s.id.split("|")[0]] ?? s.model.label;
    const level = note(s.reasoningLevel);
    return {
      id: s.id,
      label: (harnesses.get(s.model.label)?.size ?? 0) > 1 ? `${label} (${harness})` : label,
      ...(level ? { note: level } : {}),
      vendor: vendor(s),
      harness,
      accuracy: s.accuracy,
      costPerTask: s.costPerTaskUsd ?? 0,
    };
  });
}

/**
 * The benchmark in an API answer, or null when the answer has nothing the page can show: no release
 * of ours, or one without a priced Dari Router result. Throws when the answer is not the shape the
 * API gives today, so the caller can keep the bundled copy instead of drawing half of something.
 */
export function benchmarkOf(source: Source, body: unknown): Benchmark | null {
  const answer = body as { lines?: RawLine[]; group?: RawGroup };
  const line = answer.lines?.find((entry) => entry.release.publisher.login === PUBLISHER);
  const release: RawRelease | undefined = source.kind === "group" ? answer.group : line?.release;
  if (source.kind === "group" ? !("group" in answer) : !Array.isArray(answer.lines)) throw new Error(`${source.id}: not a results answer`);
  if (!release) return null;
  const settings = settingsOf(release.settings);
  if (!settings.some((s) => s.id === DARI && s.costPerTask > 0)) return null;
  const compareTo = settings.find((s) => s.id === source.compareTo && s.costPerTask > 0)?.id;
  const logo = answer.group?.logo;
  return {
    id: source.id,
    kind: source.kind,
    title: source.title ?? answer.group?.name ?? line?.release.repository.fullName ?? source.path,
    avatar: source.avatar ?? (logo ? new URL(logo, SELFBENCH).href : line?.release.repository.ownerAvatarUrl) ?? "/landing/logo-mark.svg",
    tasks: release.tasks,
    source: `${SELFBENCH}/${source.path}`,
    dari: DARI,
    ...(compareTo ? { compareTo } : {}),
    settings,
  };
}

/** The bundled copy of each source, by its id; a source with none shows only once the API answers. */
export const BUNDLED: Record<string, Benchmark | null> = Object.fromEntries(
  SOURCES.map((source) => {
    const body = (snapshot.sources as Record<string, unknown>)[source.id];
    return [source.id, body ? benchmarkOf(source, body) : null];
  }),
);

/** Every setting some headline may compare Dari with, whichever benchmark is showing. */
export const COMPARED = new Set(SOURCES.flatMap((source) => (source.compareTo ? [source.compareTo] : [])));

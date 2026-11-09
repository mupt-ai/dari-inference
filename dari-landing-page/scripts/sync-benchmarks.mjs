// Refreshes src/benchmarks/snapshot.json: the copy of each home page benchmark that is drawn before
// selfbench.dev answers, and whenever it doesn't. Run `bun run sync:benchmarks` and commit the
// result. Each answer is kept as the API gave it, cut down to the fields the page reads, so the
// bundled copy and a live answer go through the same code (benchmarkOf in data.ts).
//
// The sources are read from data.ts itself, so there is one list. A source the site no longer has
// is left out of the copy, and the page then shows it only if it comes back.
import { readFileSync, writeFileSync } from "node:fs";
import { fileURLToPath } from "node:url";

const here = (path) => fileURLToPath(new URL(path, import.meta.url));
const source = readFileSync(here("../src/benchmarks/data.ts"), "utf8");
const list = /export const SOURCES: Source\[\] = (\[[\s\S]*?\n\]);/.exec(source)?.[1];
if (!list) throw new Error("SOURCES not found in data.ts");
// The list is a plain literal: object keys, strings and commas.
const SOURCES = new Function(`return ${list}`)();
const SELFBENCH = "https://selfbench.dev";

const setting = (s) => ({
  id: s.id,
  model: { name: s.model.name, label: s.model.label },
  harness: s.harness,
  reasoningLevel: s.reasoningLevel,
  custom: s.custom,
  accuracy: s.accuracy,
  costPerTaskUsd: s.costPerTaskUsd,
});
const release = (r) => ({ tasks: r.tasks, settings: r.settings.map(setting) });

const sources = {};
for (const entry of SOURCES) {
  const url = `${SELFBENCH}/api/public/${entry.kind === "group" ? entry.path : `results/${entry.path}`}`;
  const response = await fetch(url);
  if (response.status === 404) {
    console.warn(`${entry.id}: nothing released at ${url}; left out`);
    continue;
  }
  if (!response.ok) throw new Error(`${entry.id}: ${response.status} from ${url}`);
  const body = await response.json();
  sources[entry.id] = body.group
    ? { group: { name: body.group.name, logo: body.group.logo, ...release(body.group) } }
    : {
        lines: body.lines.map((line) => ({
          release: {
            publisher: { login: line.release.publisher.login },
            repository: { fullName: line.release.repository.fullName, ownerAvatarUrl: line.release.repository.ownerAvatarUrl },
            ...release(line.release),
          },
        })),
      };
  const kept = body.group ?? body.lines[0]?.release;
  console.log(`${entry.id}: ${kept?.tasks} tasks, ${kept?.settings.length} settings`);
}
writeFileSync(here("../src/benchmarks/snapshot.json"), `${JSON.stringify({ syncedAt: new Date().toISOString().slice(0, 10), sources }, null, 2)}\n`);

import { useEffect, useMemo, useState } from "react";
import { apiUrl, type Benchmark, benchmarkOf, BUNDLED, SOURCES } from "./data";

/**
 * The benchmarks to show, in SOURCES' order: the bundled copies at first, each replaced by its
 * current release once selfbench.dev answers. A benchmark the site no longer has (404, or a release
 * without a Dari result) is dropped from the page. Any other failure (offline, a 429, an answer in
 * a shape this page doesn't know) keeps the bundled copy, so the chart never goes blank over it.
 */
export function useBenchmarks(): Benchmark[] {
  const [live, setLive] = useState<Record<string, Benchmark | null>>({});
  useEffect(() => {
    const stop = new AbortController();
    for (const source of SOURCES) {
      fetch(apiUrl(source), { signal: stop.signal })
        .then(async (response) => {
          if (response.status === 404) return null;
          if (!response.ok) return undefined;
          return benchmarkOf(source, await response.json());
        })
        .catch(() => undefined)
        .then((benchmark) => {
          if (benchmark !== undefined && !stop.signal.aborted) setLive((known) => ({ ...known, [source.id]: benchmark }));
        });
    }
    return () => stop.abort();
  }, []);
  return useMemo(
    () =>
      SOURCES.flatMap((source) => {
        const benchmark = source.id in live ? live[source.id] : BUNDLED[source.id];
        return benchmark ? [benchmark] : [];
      }),
    [live],
  );
}

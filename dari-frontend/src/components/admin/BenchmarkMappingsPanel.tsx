import {
  useEffect,
  useMemo,
  useState,
  type FormEvent,
  type ReactNode,
} from "react";
import { RefreshCw, Tags } from "lucide-react";

import { Banner } from "@/components/admin/AdminFeedback";
import { Button } from "@/components/ui/button";
import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from "@/components/ui/card";
import { ConfirmDialog } from "@/components/ui/confirm-dialog";
import { DropdownSelect } from "@/components/ui/dropdown-select";
import { Input } from "@/components/ui/input";
import {
  Sheet,
  SheetContent,
  SheetDescription,
  SheetFooter,
  SheetHeader,
  SheetTitle,
} from "@/components/ui/sheet";
import {
  createAdminPublicBenchmarkAlias,
  deleteAdminPublicBenchmarkAlias,
  getAdminRouterModelCatalog,
  listAdminPublicBenchmarkAliases,
  runAdminPublicBenchmarkSync,
  updateAdminPublicBenchmarkAlias,
  type AdminPublicBenchmarkAlias,
  type AdminPublicBenchmarkSyncResult,
  type PublicBenchmarkSourceId,
} from "@/lib/admin";
import {
  listEvals,
  type EvalSummary,
  type RouterModel,
} from "@/lib/auth";
import {
  THINKING_LEVEL_OPTIONS,
  thinkingLevelLabel,
  type ReasoningEffort,
} from "@/lib/reasoning";
import {
  supportedThinkingLevelsForModel,
  thinkingLevelForModel,
} from "@/routes/routerModels";

const SOURCE_LABELS: Record<PublicBenchmarkSourceId, string> = {
  artificial_analysis: "Artificial Analysis",
  scale_ai: "Scale AI",
  vals_ai: "Vals AI",
};
const SOURCE_IDS = Object.keys(SOURCE_LABELS) as PublicBenchmarkSourceId[];
const ALL_BENCHMARKS = "__all__";

function sourceRequiresBenchmark(sourceId: string): boolean {
  return sourceId === "scale_ai";
}

function sourceIdFromEvalUrl(sourceUrl: string | null): string | null {
  if (!sourceUrl) return null;
  if (sourceUrl.includes("artificialanalysis.ai")) return "artificial_analysis";
  if (sourceUrl.includes("labs.scale.com")) return "scale_ai";
  if (sourceUrl.includes("vals.ai")) return "vals_ai";
  return null;
}

type BenchmarkOption = { id: string; name: string; sourceId: string };

type AliasDraft = {
  sourceId: PublicBenchmarkSourceId;
  evalId: string | null;
  upstreamLabel: string;
};

type UnmappedBenchmarkLabel = {
  key: string;
  sourceId: PublicBenchmarkSourceId;
  evalId: string | null;
  upstreamLabel: string;
  benchmarkNames: string[];
};

const STATIC_BENCHMARK_OPTIONS: BenchmarkOption[] = [
  { id: "evl_public_hil", name: "HiL-Bench", sourceId: "scale_ai" },
  { id: "evl_public_mcp_atlas", name: "MCP Atlas", sourceId: "scale_ai" },
  {
    id: "evl_public_swe_bench_pro_private",
    name: "SWE-Bench Pro Private",
    sourceId: "scale_ai",
  },
  {
    id: "evl_public_swe_bench_pro_public",
    name: "SWE-Bench Pro Public",
    sourceId: "scale_ai",
  },
  {
    id: "evl_public_swe_atlas_qna",
    name: "SWE Atlas - Codebase QnA",
    sourceId: "scale_ai",
  },
  {
    id: "evl_public_swe_atlas_refactoring",
    name: "SWE Atlas - Refactoring",
    sourceId: "scale_ai",
  },
  {
    id: "evl_public_swe_atlas_tw",
    name: "SWE Atlas - Test Writing",
    sourceId: "scale_ai",
  },
];

function sourceIdFromEvalId(evalId: string): PublicBenchmarkSourceId | null {
  if (evalId.startsWith("evl_public_aa_")) return "artificial_analysis";
  if (evalId.startsWith("evl_public_vals_")) return "vals_ai";
  const staticBenchmark = STATIC_BENCHMARK_OPTIONS.find(
    (benchmark) => benchmark.id === evalId,
  );
  return (
    (staticBenchmark?.sourceId as PublicBenchmarkSourceId | undefined) ?? null
  );
}

export function BenchmarkMappingsPanel({
  active,
  currentOrgId,
}: {
  active: boolean;
  currentOrgId: string;
}) {
  const [aliases, setAliases] = useState<AdminPublicBenchmarkAlias[] | null>(
    null,
  );
  const [syncResults, setSyncResults] = useState<
    AdminPublicBenchmarkSyncResult[] | null
  >(null);
  const [models, setModels] = useState<RouterModel[]>([]);
  const [benchmarks, setBenchmarks] = useState<BenchmarkOption[]>([]);
  const [loading, setLoading] = useState(false);
  const [loadFailed, setLoadFailed] = useState(false);
  const [reloadKey, setReloadKey] = useState(0);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [actionError, setActionError] = useState<string | null>(null);
  const [info, setInfo] = useState<string | null>(null);

  const [sourceFilter, setSourceFilter] = useState<string>("all");
  const [textFilter, setTextFilter] = useState("");

  const [sheetOpen, setSheetOpen] = useState(false);
  const [editing, setEditing] = useState<AdminPublicBenchmarkAlias | null>(
    null,
  );
  const [draft, setDraft] = useState<AliasDraft | null>(null);
  const [deleting, setDeleting] = useState<AdminPublicBenchmarkAlias | null>(
    null,
  );
  const [deleteBusy, setDeleteBusy] = useState(false);
  const [deleteError, setDeleteError] = useState<string | null>(null);
  const [syncing, setSyncing] = useState(false);

  useEffect(() => {
    if (active) return;
    setSheetOpen(false);
    setEditing(null);
    setDraft(null);
    setDeleting(null);
    setDeleteError(null);
  }, [active]);

  useEffect(() => {
    if (!active) return;

    let cancelled = false;
    setAliases(null);
    setLoading(true);
    setLoadFailed(false);
    setLoadError(null);
    Promise.all([
      listAdminPublicBenchmarkAliases(),
      getAdminRouterModelCatalog(),
      // Evals only enrich benchmark display names; fall back to the static
      // options instead of blocking the alias table when the fetch fails.
      listEvals(currentOrgId).catch(() => [] as EvalSummary[]),
    ])
      .then(([aliasRows, groups, evals]) => {
        if (cancelled) return;
        setAliases(aliasRows);
        setModels(groups.flatMap((group) => group.models));
        setBenchmarks(publicBenchmarkOptions(evals));
      })
      .catch((e) => {
        if (cancelled) return;
        setLoadFailed(true);
        setLoadError(e instanceof Error ? e.message : String(e));
      })
      .finally(() => {
        if (!cancelled) setLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, [active, currentOrgId, reloadKey]);

  const benchmarkNames = useMemo(
    () => new Map(benchmarks.map((benchmark) => [benchmark.id, benchmark.name])),
    [benchmarks],
  );

  const unmappedRows = useMemo(
    () => buildUnmappedRows(syncResults, aliases, benchmarkNames),
    [aliases, benchmarkNames, syncResults],
  );

  const visibleAliases = useMemo(() => {
    if (aliases === null) return [];
    const needle = textFilter.trim().toLowerCase();
    return aliases.filter((alias) => {
      if (sourceFilter !== "all" && alias.source_id !== sourceFilter) {
        return false;
      }
      if (!needle) return true;
      const benchmarkName = alias.eval_id
        ? (benchmarkNames.get(alias.eval_id) ?? "")
        : "All Benchmarks";
      return (
        alias.upstream_label.toLowerCase().includes(needle) ||
        alias.dari_model_slug.toLowerCase().includes(needle) ||
        thinkingLevelLabel(alias.thinking_level).toLowerCase().includes(needle) ||
        (alias.eval_id ?? "").toLowerCase().includes(needle) ||
        benchmarkName.toLowerCase().includes(needle)
      );
    });
  }, [aliases, benchmarkNames, sourceFilter, textFilter]);

  const visibleUnmappedRows = useMemo(() => {
    const needle = textFilter.trim().toLowerCase();
    return unmappedRows.filter((row) => {
      if (sourceFilter !== "all" && row.sourceId !== sourceFilter) {
        return false;
      }
      if (!needle) return true;
      return (
        row.upstreamLabel.toLowerCase().includes(needle) ||
        (row.evalId ?? "All Benchmarks").toLowerCase().includes(needle) ||
        row.benchmarkNames.some((name) => name.toLowerCase().includes(needle))
      );
    });
  }, [sourceFilter, textFilter, unmappedRows]);

  function reloadMappings() {
    setAliases(null);
    setLoadFailed(false);
    setReloadKey((key) => key + 1);
  }

  function handleSaved(message: string) {
    setSheetOpen(false);
    setEditing(null);
    setDraft(null);
    reloadMappings();
    setInfo(message);
  }

  function openDraftMapping(row: UnmappedBenchmarkLabel) {
    setEditing(null);
    setDraft({
      sourceId: row.sourceId,
      evalId: row.evalId,
      upstreamLabel: row.upstreamLabel,
    });
    setSheetOpen(true);
  }

  async function handleDelete() {
    if (!deleting) return;
    setDeleteBusy(true);
    setDeleteError(null);
    try {
      await deleteAdminPublicBenchmarkAlias(deleting.id);
      setDeleting(null);
      reloadMappings();
      setInfo(
        `Deleted mapping for ${deleting.upstream_label}. Scores go inactive on the next sync.`,
      );
    } catch (e) {
      setDeleteError(e instanceof Error ? e.message : String(e));
    } finally {
      setDeleteBusy(false);
    }
  }

  async function handleSync() {
    setSyncing(true);
    setActionError(null);
    setInfo(null);
    try {
      const results = await runAdminPublicBenchmarkSync();
      setSyncResults(results);
      const failed = results.filter((result) => result.error !== null);
      const synced = results.filter(
        (result) => !result.skipped && result.error === null,
      );
      const unmappedCount = new Set(
        results.flatMap((result) => result.unmapped_labels),
      ).size;
      const summary = `Synced ${synced.length} benchmarks, ${unmappedCount} unmapped upstream labels.`;
      if (failed.length > 0) {
        setActionError(
          `${summary} Failed: ${failed
            .map((result) => `${result.eval_id} (${result.error})`)
            .join(", ")}.`,
        );
      } else {
        reloadMappings();
        setInfo(summary);
      }
    } catch (e) {
      setActionError(e instanceof Error ? e.message : String(e));
    } finally {
      setSyncing(false);
    }
  }

  return (
    <section hidden={!active}>
      {loadError ? (
        <Banner variant="error" onDismiss={() => setLoadError(null)}>
          {loadError}
        </Banner>
      ) : null}
      {actionError ? (
        <Banner variant="error" onDismiss={() => setActionError(null)}>
          {actionError}
        </Banner>
      ) : null}
      {info ? (
        <Banner variant="success" onDismiss={() => setInfo(null)}>
          {info}
        </Banner>
      ) : null}

      <Card className="mb-6">
        <CardHeader>
          <div className="flex items-start justify-between gap-4">
            <div className="flex items-start gap-2.5">
              <Tags className="mt-0.5 h-4 w-4 shrink-0 text-muted-foreground" />
              <div>
                <CardTitle className="text-base">Benchmark Mappings</CardTitle>
                <CardDescription className="mt-1">
                  Map upstream leaderboard model labels to Dari model slugs and
                  reasoning levels. Mapping changes take effect on the next sync
                  run.
                </CardDescription>
              </div>
            </div>
            <Button
              type="button"
              className="gap-2"
              onClick={() => void handleSync()}
              disabled={syncing}
            >
              <RefreshCw className="h-3.5 w-3.5" />
              {syncing ? "Syncing…" : "Run Sync"}
            </Button>
          </div>
        </CardHeader>
        <CardContent>
          <div className="mb-4 flex flex-wrap items-center gap-2">
            <DropdownSelect
              ariaLabel="Filter by source"
              value={sourceFilter}
              onValueChange={setSourceFilter}
              options={[
                { value: "all", label: "All Sources" },
                ...SOURCE_IDS.map((sourceId) => ({
                  value: sourceId,
                  label: SOURCE_LABELS[sourceId],
                })),
              ]}
            />
            <Input
              value={textFilter}
              onChange={(e) => setTextFilter(e.target.value)}
              placeholder="Filter labels, slugs, or benchmarks…"
              className="max-w-sm"
              aria-label="Filter mappings and unmapped labels"
            />
            <Button
              type="button"
              variant="outline"
              className="ml-auto"
              onClick={() => {
                setEditing(null);
                setDraft(null);
                setSheetOpen(true);
              }}
            >
              Add Mapping
            </Button>
          </div>

          {aliases === null ? (
            <div className="border border-border bg-muted/20 p-4 text-sm text-muted-foreground">
              {loading || !loadFailed
                ? "Loading mappings…"
                : "Mappings failed to load."}
            </div>
          ) : visibleAliases.length === 0 ? (
            <div className="border border-border bg-muted/20 p-4 text-sm text-muted-foreground">
              {aliases.length === 0
                ? "No mappings have been configured yet."
                : "No mappings match the current filters."}
            </div>
          ) : (
            <div className="overflow-x-auto border border-border">
              <table className="w-full min-w-[1000px] text-sm">
                <thead>
                  <tr className="border-b border-border text-left">
                    <Th>Source</Th>
                    <Th>Benchmark</Th>
                    <Th>Upstream Label</Th>
                    <Th>Dari Model Slug</Th>
                    <Th>Reasoning Effort</Th>
                    <Th>Notes</Th>
                    <Th>Updated</Th>
                    <Th>
                      <span className="sr-only">Actions</span>
                    </Th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-border">
                  {visibleAliases.map((alias) => (
                    <tr key={alias.id} className="hover:bg-muted/30">
                      <td className="px-3 py-2 whitespace-nowrap text-xs uppercase tracking-widest text-muted-foreground">
                        {SOURCE_LABELS[alias.source_id]}
                      </td>
                      <td className="whitespace-nowrap px-3 py-2 text-muted-foreground">
                        {alias.eval_id
                          ? (benchmarkNames.get(alias.eval_id) ?? alias.eval_id)
                          : "All Benchmarks"}
                      </td>
                      <td className="whitespace-nowrap px-3 py-2 font-mono">
                        {alias.upstream_label}
                      </td>
                      <td className="whitespace-nowrap px-3 py-2 font-mono">
                        {alias.dari_model_slug}
                      </td>
                      <td className="whitespace-nowrap px-3 py-2">
                        {thinkingLevelLabel(alias.thinking_level)}
                      </td>
                      <td className="max-w-48 truncate px-3 py-2 text-muted-foreground">
                        {alias.notes ?? ""}
                      </td>
                      <td className="px-3 py-2 whitespace-nowrap text-xs text-muted-foreground">
                        {alias.updated_at.slice(0, 10)}
                      </td>
                      <td className="px-3 py-2">
                        <div className="flex justify-end gap-2 whitespace-nowrap">
                          <Button
                            type="button"
                            variant="outline"
                            size="sm"
                            onClick={() => {
                              setEditing(alias);
                              setSheetOpen(true);
                            }}
                          >
                            Edit
                          </Button>
                          <Button
                            type="button"
                            variant="outline"
                            size="sm"
                            onClick={() => {
                              setDeleteError(null);
                              setDeleting(alias);
                            }}
                          >
                            Delete
                          </Button>
                        </div>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </CardContent>
      </Card>

      <Card className="mb-6">
        <CardHeader>
          <CardTitle className="text-base">Unmapped Upstream Labels</CardTitle>
          <CardDescription className="mt-1">
            Run sync to collect upstream labels that no mapping claimed, then
            create a prefilled mapping from the row.
          </CardDescription>
        </CardHeader>
        <CardContent>
          {syncResults === null ? (
            <div className="border border-border bg-muted/20 p-4 text-sm text-muted-foreground">
              Run Sync to load unmapped upstream labels.
            </div>
          ) : unmappedRows.length === 0 ? (
            <div className="border border-border bg-muted/20 p-4 text-sm text-muted-foreground">
              No unmapped labels in the latest sync result.
            </div>
          ) : visibleUnmappedRows.length === 0 ? (
            <div className="border border-border bg-muted/20 p-4 text-sm text-muted-foreground">
              No unmapped labels match the current filters.
            </div>
          ) : (
            <div className="overflow-x-auto border border-border">
              <table className="w-full text-sm">
                <thead>
                  <tr className="border-b border-border text-left">
                    <Th>Source</Th>
                    <Th>Scope</Th>
                    <Th>Upstream Label</Th>
                    <Th>
                      <span className="sr-only">Actions</span>
                    </Th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-border">
                  {visibleUnmappedRows.map((row) => (
                    <tr key={row.key} className="hover:bg-muted/30">
                      <td className="px-3 py-2 whitespace-nowrap text-xs uppercase tracking-widest text-muted-foreground">
                        {SOURCE_LABELS[row.sourceId]}
                      </td>
                      <td className="px-3 py-2 text-muted-foreground">
                        {unmappedScopeLabel(row)}
                      </td>
                      <td className="px-3 py-2 font-mono">
                        {row.upstreamLabel}
                      </td>
                      <td className="px-3 py-2">
                        <div className="flex justify-end whitespace-nowrap">
                          <Button
                            type="button"
                            variant="outline"
                            size="sm"
                            onClick={() => openDraftMapping(row)}
                          >
                            Create Mapping
                          </Button>
                        </div>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </CardContent>
      </Card>

      <AliasSheet
        open={sheetOpen}
        onOpenChange={(open) => {
          setSheetOpen(open);
          if (!open) {
            setEditing(null);
            setDraft(null);
          }
        }}
        editing={editing}
        draft={draft}
        models={models}
        benchmarks={benchmarks}
        onSaved={handleSaved}
      />

      <ConfirmDialog
        open={deleting !== null}
        onOpenChange={(open) => {
          if (!open) setDeleting(null);
        }}
        title="Delete Mapping"
        description={
          deleting
            ? `Delete the mapping ${deleting.upstream_label} → ${deleting.dari_model_slug}? Its scores are marked inactive on the next sync.`
            : undefined
        }
        confirmLabel="Delete"
        variant="destructive"
        confirming={deleteBusy}
        error={deleteError}
        onConfirm={() => void handleDelete()}
      />
    </section>
  );
}

function publicBenchmarkOptions(evals: EvalSummary[]): BenchmarkOption[] {
  const byId = new Map(
    STATIC_BENCHMARK_OPTIONS.map((benchmark) => [benchmark.id, benchmark]),
  );
  for (const item of evals) {
    if (
      item.visibility !== "global" ||
      item.source_kind !== "dari_curated" ||
      !item.id.startsWith("evl_public_")
    ) {
      continue;
    }
    const sourceId = sourceIdFromEvalUrl(item.source_url);
    if (!sourceId) continue;
    byId.set(item.id, { id: item.id, name: item.name, sourceId });
  }
  return Array.from(byId.values()).sort((a, b) => a.name.localeCompare(b.name));
}

function buildUnmappedRows(
  syncResults: AdminPublicBenchmarkSyncResult[] | null,
  aliases: AdminPublicBenchmarkAlias[] | null,
  benchmarkNames: Map<string, string>,
): UnmappedBenchmarkLabel[] {
  if (syncResults === null) return [];
  const rows = new Map<string, UnmappedBenchmarkLabel>();
  for (const result of syncResults) {
    const sourceId = sourceIdFromEvalId(result.eval_id);
    if (sourceId === null) continue;
    const evalId = sourceRequiresBenchmark(sourceId) ? result.eval_id : null;
    for (const upstreamLabel of result.unmapped_labels) {
      const label = upstreamLabel.trim();
      if (!label) continue;
      if (aliasAlreadyClaimsLabel(aliases, sourceId, evalId, label)) continue;
      const key = `${sourceId}:${evalId ?? ALL_BENCHMARKS}:${label}`;
      const benchmarkName = benchmarkNames.get(result.eval_id) ?? result.eval_id;
      const existing = rows.get(key);
      if (existing) {
        if (!existing.benchmarkNames.includes(benchmarkName)) {
          existing.benchmarkNames.push(benchmarkName);
        }
        continue;
      }
      rows.set(key, {
        key,
        sourceId,
        evalId,
        upstreamLabel: label,
        benchmarkNames: [benchmarkName],
      });
    }
  }
  return Array.from(rows.values()).sort((a, b) => {
    const sourceOrder = SOURCE_LABELS[a.sourceId].localeCompare(
      SOURCE_LABELS[b.sourceId],
    );
    if (sourceOrder !== 0) return sourceOrder;
    const scopeOrder = unmappedScopeLabel(a).localeCompare(unmappedScopeLabel(b));
    if (scopeOrder !== 0) return scopeOrder;
    return a.upstreamLabel.localeCompare(b.upstreamLabel);
  });
}

function aliasAlreadyClaimsLabel(
  aliases: AdminPublicBenchmarkAlias[] | null,
  sourceId: PublicBenchmarkSourceId,
  evalId: string | null,
  upstreamLabel: string,
): boolean {
  if (aliases === null) return false;
  return aliases.some((alias) => {
    if (alias.source_id !== sourceId || alias.upstream_label !== upstreamLabel) {
      return false;
    }
    return alias.eval_id === null || evalId === null || alias.eval_id === evalId;
  });
}

function unmappedScopeLabel(row: UnmappedBenchmarkLabel): string {
  if (row.evalId !== null) return row.benchmarkNames[0] ?? row.evalId;
  if (row.benchmarkNames.length === 1) return "All Benchmarks";
  return `All Benchmarks (${row.benchmarkNames.length} Seen)`;
}

function AliasSheet({
  open,
  onOpenChange,
  editing,
  draft,
  models,
  benchmarks,
  onSaved,
}: {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  editing: AdminPublicBenchmarkAlias | null;
  draft: AliasDraft | null;
  models: RouterModel[];
  benchmarks: BenchmarkOption[];
  onSaved: (message: string) => void;
}) {
  const [sourceId, setSourceId] = useState<string>("");
  const [evalId, setEvalId] = useState<string>(ALL_BENCHMARKS);
  const [upstreamLabel, setUpstreamLabel] = useState("");
  const [modelSlug, setModelSlug] = useState("");
  const [thinkingLevel, setThinkingLevel] = useState<ReasoningEffort | "">("");
  const [notes, setNotes] = useState("");
  const [busy, setBusy] = useState(false);
  const [sheetError, setSheetError] = useState<string | null>(null);

  useEffect(() => {
    if (!open) return;
    setSourceId(editing?.source_id ?? draft?.sourceId ?? "");
    setEvalId(editing?.eval_id ?? draft?.evalId ?? ALL_BENCHMARKS);
    setUpstreamLabel(editing?.upstream_label ?? draft?.upstreamLabel ?? "");
    const nextModelSlug = editing?.dari_model_slug ?? "";
    const nextModel = models.find((model) => model.id === nextModelSlug);
    setModelSlug(nextModelSlug);
    setThinkingLevel(
      thinkingLevelForModel(nextModel, editing?.thinking_level) ?? "",
    );
    setNotes(editing?.notes ?? "");
    setSheetError(null);
  }, [draft, editing, models, open]);

  const selectedModel = useMemo(
    () => models.find((model) => model.id === modelSlug),
    [modelSlug, models],
  );
  const supportedThinkingLevels = useMemo(
    () => supportedThinkingLevelsForModel(selectedModel),
    [selectedModel],
  );

  const benchmarkOptions = useMemo(
    () => [
      ...(sourceRequiresBenchmark(sourceId)
        ? []
        : [{ value: ALL_BENCHMARKS, label: "All Benchmarks" }]),
      ...benchmarks
        .filter((benchmark) => benchmark.sourceId === sourceId)
        .map((benchmark) => ({ value: benchmark.id, label: benchmark.name })),
    ],
    [benchmarks, sourceId],
  );
  const benchmarkHint = sourceRequiresBenchmark(sourceId)
    ? "Scale AI mappings must target one benchmark."
    : "All Benchmarks applies the mapping to every benchmark of the source.";

  async function handleSubmit(e: FormEvent<HTMLFormElement>) {
    e.preventDefault();
    const trimmedUpstreamLabel = upstreamLabel.trim();
    const trimmedNotes = notes.trim();
    if (!editing && !sourceId) {
      setSheetError("Choose a source.");
      return;
    }
    if (!editing && !trimmedUpstreamLabel) {
      setSheetError("Enter an upstream label.");
      return;
    }
    if (
      !editing &&
      sourceRequiresBenchmark(sourceId) &&
      evalId === ALL_BENCHMARKS
    ) {
      setSheetError("Choose a Scale AI benchmark.");
      return;
    }
    if (!selectedModel) {
      setSheetError("Choose a Dari model slug.");
      return;
    }
    if (!thinkingLevel || !supportedThinkingLevels.includes(thinkingLevel)) {
      setSheetError("Choose a reasoning effort supported by this model.");
      return;
    }
    setBusy(true);
    setSheetError(null);
    try {
      if (editing) {
        await updateAdminPublicBenchmarkAlias(editing.id, {
          dari_model_slug: modelSlug,
          thinking_level: thinkingLevel,
          notes: trimmedNotes ? trimmedNotes : null,
        });
        onSaved(`Updated mapping for ${editing.upstream_label}.`);
      } else {
        await createAdminPublicBenchmarkAlias({
          source_id: sourceId as PublicBenchmarkSourceId,
          eval_id: evalId === ALL_BENCHMARKS ? null : evalId,
          upstream_label: trimmedUpstreamLabel,
          dari_model_slug: modelSlug,
          thinking_level: thinkingLevel,
          notes: trimmedNotes ? trimmedNotes : null,
        });
        onSaved(`Created mapping for ${trimmedUpstreamLabel}.`);
      }
    } catch (err) {
      setSheetError(err instanceof Error ? err.message : String(err));
    } finally {
      setBusy(false);
    }
  }

  return (
    <Sheet open={open} onOpenChange={onOpenChange}>
      <SheetContent side="right" className="flex flex-col gap-6">
        <SheetHeader>
          <SheetTitle>{editing ? "Edit Mapping" : "Add Mapping"}</SheetTitle>
          <SheetDescription>
            {editing
              ? `${SOURCE_LABELS[editing.source_id]} · ${editing.upstream_label}`
              : "Map one upstream leaderboard label to a Dari model slug and reasoning level."}
          </SheetDescription>
        </SheetHeader>

        <form
          onSubmit={handleSubmit}
          className="flex flex-1 flex-col gap-5 overflow-y-auto"
        >
          {editing ? null : (
            <>
              <Field label="Source">
                <DropdownSelect
                  ariaLabel="Source"
                  value={sourceId}
                  onValueChange={(next) => {
                    setSourceId(next);
                    setEvalId(ALL_BENCHMARKS);
                  }}
                  placeholder="Select a source…"
                  options={SOURCE_IDS.map((id) => ({
                    value: id,
                    label: SOURCE_LABELS[id],
                  }))}
                  className="w-full"
                />
              </Field>

              <Field label="Benchmark" hint={benchmarkHint}>
                <DropdownSelect
                  ariaLabel="Benchmark"
                  value={evalId}
                  onValueChange={setEvalId}
                  options={benchmarkOptions}
                  disabled={!sourceId}
                  className="w-full"
                />
              </Field>

              <Field
                label="Upstream Label"
                htmlFor="alias-upstream-label"
                hint="Matched exactly against leaderboard rows — copy it verbatim from the source page or the sync unmapped-labels output."
              >
                <Input
                  id="alias-upstream-label"
                  value={upstreamLabel}
                  onChange={(e) => setUpstreamLabel(e.target.value)}
                  placeholder="e.g. gemini-3-5-pro"
                  required
                />
              </Field>
            </>
          )}

          <Field
            label="Dari Model Slug"
            hint="Must exist in the router model catalog."
          >
            <DropdownSelect
              ariaLabel="Dari model slug"
              value={modelSlug}
              onValueChange={(value) => {
                const nextModel = models.find((model) => model.id === value);
                setModelSlug(value);
                setThinkingLevel(
                  thinkingLevelForModel(
                    nextModel,
                    thinkingLevel || undefined,
                  ) ?? "",
                );
              }}
              placeholder="Select a model…"
              options={models.map((model) => ({
                value: model.id,
                label: model.id,
              }))}
              className="w-full"
            />
          </Field>

          <Field
            label="Reasoning Effort"
            hint="The reasoning level used for this exact upstream leaderboard row."
          >
            <DropdownSelect
              ariaLabel="Reasoning effort"
              value={thinkingLevel}
              onValueChange={(value) =>
                setThinkingLevel(value as ReasoningEffort)
              }
              options={THINKING_LEVEL_OPTIONS.filter((option) =>
                supportedThinkingLevels.includes(option.value),
              ).map((option) => ({
                value: option.value,
                label: option.label,
              }))}
              placeholder="Select a model first…"
              disabled={!selectedModel || supportedThinkingLevels.length === 0}
              className="w-full"
            />
          </Field>

          <Field label="Notes" htmlFor="alias-notes" optional>
            <Input
              id="alias-notes"
              value={notes}
              onChange={(e) => setNotes(e.target.value)}
              placeholder="e.g. official leaderboard row"
            />
          </Field>

          <div className="border border-border bg-muted/20 p-3 text-xs text-muted-foreground">
            <span className="font-medium text-foreground">Mapping rules.</span>{" "}
            Variants (mini/nano) are distinct models — never fold them in.
            Setting rows (high/medium/non-reasoning) are the same model, but
            each mapping keeps its exact reasoning level. Each model can have
            only one upstream row at a given reasoning level for this benchmark
            scope.
          </div>

          {sheetError ? (
            <div className="border border-destructive/50 bg-destructive/10 p-3 text-sm">
              {sheetError}
            </div>
          ) : null}

          <SheetFooter className="mt-auto pt-2">
            <Button
              type="button"
              variant="outline"
              onClick={() => onOpenChange(false)}
              disabled={busy}
            >
              Cancel
            </Button>
            <Button type="submit" disabled={busy}>
              {busy
                ? "Saving…"
                : editing
                  ? "Save Mapping"
                  : "Create Mapping"}
            </Button>
          </SheetFooter>
        </form>
      </SheetContent>
    </Sheet>
  );
}

function Th({ children }: { children: ReactNode }) {
  return (
    <th className="whitespace-nowrap px-3 py-2 text-xs font-normal uppercase tracking-widest text-muted-foreground">
      {children}
    </th>
  );
}

function Field({
  label,
  htmlFor,
  hint,
  optional,
  children,
}: {
  label: string;
  htmlFor?: string;
  hint?: string;
  optional?: boolean;
  children: ReactNode;
}) {
  return (
    <div className="flex flex-col gap-1.5">
      <label htmlFor={htmlFor} className="text-sm font-medium">
        {label}
        {optional ? (
          <span className="ml-1 text-xs font-normal text-muted-foreground">
            (optional)
          </span>
        ) : null}
      </label>
      {children}
      {hint ? (
        <p className="text-xs text-muted-foreground">{hint}</p>
      ) : null}
    </div>
  );
}

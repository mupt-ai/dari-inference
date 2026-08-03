import { useMemo, useState, type ReactNode } from "react";
import { Link } from "react-router-dom";
import { Check, Search, TriangleAlert, X } from "lucide-react";
import { HelpTooltip } from "@/components/EvalFormSections";
import { RouterEvalCoverageDetails } from "@/components/RouterEvalCoverageDetails";
import { Checkbox } from "@/components/ui/checkbox";
import { Input } from "@/components/ui/input";
import { useEvalScoreCoverage } from "@/hooks/useEvalScoreCoverage";
import type { EvalSummary } from "@/lib/auth";
import {
  missingEvalScoreCoverage,
  type MissingEvalScoreCoverage,
} from "@/lib/evalScoreCoverage";
import { formatScoreRange } from "@/lib/evalScoreRange";
import type { ReasoningEffort } from "@/lib/reasoning";
import { buildEvalGroups, type EvalGroup } from "@/lib/routerEvalGroups";

const ROUTER_EVAL_IMPORTS_MAX_COUNT = 10;

type EvalTab = "your" | "public";

export function RouterEvalChecklist({
  evals,
  value,
  onChange,
  disabled,
  organizationId,
  modelThinkingLevels,
  evalScoreImputation,
  onEvalScoreImputationChange,
}: {
  evals: EvalSummary[];
  value: string[];
  onChange: (next: string[]) => void;
  disabled?: boolean;
  organizationId: string;
  modelThinkingLevels: Record<string, ReasoningEffort[]>;
  evalScoreImputation: boolean;
  onEvalScoreImputationChange: (next: boolean) => void;
}) {
  const [query, setQuery] = useState("");
  const [activeTab, setActiveTab] = useState<EvalTab>(() => {
    const hasYourEvals = evals.some((item) => item.organization_id !== null);
    const hasPublicEvals = evals.some((item) => item.organization_id === null);
    return hasYourEvals || !hasPublicEvals ? "your" : "public";
  });
  const selected = useMemo(() => new Set(value), [value]);
  const importLimitReached = selected.size >= ROUTER_EVAL_IMPORTS_MAX_COUNT;
  const evalsById = useMemo(
    () => new Map(evals.map((item) => [item.id, item])),
    [evals]
  );
  const groups = useMemo(() => buildEvalGroups(evals, query), [evals, query]);

  const yourGroup = groups.find((group) => group.kind === "organization")!;
  const publicGroup = groups.find((group) => group.kind === "global")!;

  const activeGroup = activeTab === "your" ? yourGroup : publicGroup;
  const showSourceSections =
    activeGroup.kind === "global" &&
    activeGroup.sourceGroups.some((group) => group.name !== null);
  const selectedItems = useMemo(() => {
    const seen = new Set<string>();
    return value.flatMap((evalId) => {
      if (seen.has(evalId)) return [];
      seen.add(evalId);
      const item = evalsById.get(evalId);
      return [{ id: evalId, name: item?.name ?? evalId, item: item ?? null }];
    });
  }, [evalsById, value]);

  const enabledModelCount = Object.keys(modelThinkingLevels).length;
  const { scoreCoverage, error: coverageError } = useEvalScoreCoverage(
    organizationId,
    value,
    value.length > 0
  );
  const missingCoverageByEval = useMemo(() => {
    if (scoreCoverage === null || enabledModelCount === 0) {
      return new Map<string, MissingEvalScoreCoverage>();
    }
    return new Map(
      missingEvalScoreCoverage(value, scoreCoverage, modelThinkingLevels, {
        impute: evalScoreImputation,
      }).map(
        (item) => [item.evalId, item]
      )
    );
  }, [
    enabledModelCount,
    evalScoreImputation,
    modelThinkingLevels,
    scoreCoverage,
    value,
  ]);

  const toggle = (evalId: string) => {
    const next = new Set(selected);
    if (next.has(evalId)) {
      next.delete(evalId);
    } else if (next.size < ROUTER_EVAL_IMPORTS_MAX_COUNT) {
      next.add(evalId);
    }
    onChange([...next]);
  };

  const removeSelected = (evalId: string) => {
    onChange(value.filter((selectedEvalId) => selectedEvalId !== evalId));
  };

  return (
    <div className="space-y-3">
      <div className="flex items-start justify-between gap-3">
        <div>
          <div className="text-sm font-medium">Evals</div>
          <p className="mt-1 text-sm text-muted-foreground">
            Pick evals that are important to your task. The router uses them to
            inform routing decisions. The Selected Evals panel shows what each
            eval measures and whether it has scores for your enabled models.
          </p>
        </div>
        <span
          className={`shrink-0 text-xs ${
            importLimitReached ? "text-brand" : "text-muted-foreground"
          }`}
        >
          {value.length}/{ROUTER_EVAL_IMPORTS_MAX_COUNT} Selected
        </span>
      </div>

      {importLimitReached ? (
        <p id="router-eval-import-limit" className="text-xs text-muted-foreground">
          Selection limit reached. Remove an eval to add another.
        </p>
      ) : null}

      <EvalScoreImputationToggle
        checked={evalScoreImputation}
        onCheckedChange={onEvalScoreImputationChange}
        disabled={disabled}
      />
      <div className="grid border border-border md:grid-cols-[minmax(0,1fr)_20rem]">
        <div className="max-h-[32rem] overflow-y-auto">
          <div className="sticky top-0 z-20 flex h-11 items-center justify-between gap-3 border-b border-border bg-background px-3">
            <div className="flex h-full items-center gap-6">
              <HeaderTabButton
                active={activeTab === "your"}
                onClick={() => setActiveTab("your")}
              >
                {yourGroup.label}
              </HeaderTabButton>
              <HeaderTabButton
                active={activeTab === "public"}
                onClick={() => setActiveTab("public")}
              >
                {publicGroup.label}
              </HeaderTabButton>
            </div>
            <div className="relative w-48 shrink-0">
              <Search className="pointer-events-none absolute left-2 top-1/2 h-3.5 w-3.5 -translate-y-1/2 text-muted-foreground" />
              <Input
                type="search"
                value={query}
                onChange={(event) => setQuery(event.target.value)}
                placeholder="Filter Evals…"
                aria-label="Filter Evals"
                className="h-7 pl-7 text-xs"
                disabled={disabled}
              />
            </div>
          </div>

          {activeGroup.items.length === 0 ? (
            <div className="p-3">
              <EmptyGroup group={activeGroup} query={query} />
            </div>
          ) : showSourceSections ? (
            <div>
              {activeGroup.sourceGroups.map((group, index) => (
                <div
                  key={group.key}
                  className={index > 0 ? "border-t border-border" : undefined}
                >
                  <div className="flex items-baseline justify-between gap-3 border-b border-border bg-muted px-3 py-1.5">
                    <span className="text-[10px] uppercase tracking-widest text-muted-foreground">
                      {group.label}
                    </span>
                    <span className="text-[10px] text-muted-foreground">
                      {group.items.length}
                    </span>
                  </div>
                  <div className="divide-y divide-border">
                    {group.items.map((item) => (
                      <EvalChecklistItem
                        key={item.id}
                        item={item}
                        selected={selected.has(item.id)}
                        disabled={disabled}
                        limitReached={importLimitReached}
                        onToggle={toggle}
                      />
                    ))}
                  </div>
                </div>
              ))}
            </div>
          ) : (
            <div className="divide-y divide-border">
              {activeGroup.items.map((item) => (
                <EvalChecklistItem
                  key={item.id}
                  item={item}
                  selected={selected.has(item.id)}
                  disabled={disabled}
                  limitReached={importLimitReached}
                  onToggle={toggle}
                />
              ))}
            </div>
          )}
        </div>

        <aside
          aria-label="Selected Evals"
          className="border-t border-border md:max-h-[32rem] md:overflow-y-auto md:border-l md:border-t-0"
        >
          <div className="sticky top-0 z-10 flex h-11 items-center justify-between gap-3 border-b border-border bg-background px-4">
            <span className="text-sm font-medium leading-none">Selected Evals</span>
            <span className="text-xs leading-none text-muted-foreground">
              {value.length}/{ROUTER_EVAL_IMPORTS_MAX_COUNT}
            </span>
          </div>

          {selectedItems.length === 0 ? (
            <p className="px-4 py-3 text-xs text-muted-foreground">
              Select evals from the list to see what each one measures and
              whether it has scores for your enabled models.
            </p>
          ) : (
            <div className="divide-y divide-border">
              {selectedItems.map((selectedItem) => (
                <SelectedEvalSection
                  key={selectedItem.id}
                  evalId={selectedItem.id}
                  name={selectedItem.name}
                  item={selectedItem.item}
                  disabled={disabled}
                  onRemove={removeSelected}
                  enabledModelCount={enabledModelCount}
                  coverageLoading={scoreCoverage === null}
                  coverageError={coverageError}
                  missing={missingCoverageByEval.get(selectedItem.id) ?? null}
                  imputationEnabled={evalScoreImputation}
                />
              ))}
            </div>
          )}
        </aside>
      </div>
    </div>
  );
}

function EmptyGroup({ group, query }: { group: EvalGroup; query: string }) {
  const trimmed = query.trim();
  if (trimmed && group.totalItems > 0) {
    return (
      <p className="text-sm text-muted-foreground">No matches for "{trimmed}".</p>
    );
  }
  if (group.kind === "global") {
    return (
      <p className="text-sm text-muted-foreground">
        No Public Evals are available yet.
      </p>
    );
  }
  return (
    <p className="text-sm text-muted-foreground">
      No evals yet.{" "}
      <Link to="/evals" className="text-foreground underline underline-offset-2">
        Create one
      </Link>
      .
    </p>
  );
}

function EvalChecklistItem({
  item,
  selected,
  disabled,
  limitReached,
  onToggle,
}: {
  item: EvalSummary;
  selected: boolean;
  disabled?: boolean;
  limitReached: boolean;
  onToggle: (evalId: string) => void;
}) {
  const atLimit = !selected && limitReached;
  const unavailable = disabled || atLimit;
  return (
    <label
      title={item.name}
      className={`relative flex min-w-0 items-start gap-2.5 px-3 py-2 text-sm transition-colors ${
        selected ? "bg-muted/20" : ""
      } ${
        unavailable
          ? "cursor-not-allowed opacity-60"
          : "cursor-pointer hover:bg-muted/30"
      }`}
    >
      {selected ? (
        <span
          aria-hidden="true"
          className="pointer-events-none absolute inset-y-0 left-0 w-0.5 bg-brand"
        />
      ) : null}
      <Checkbox
        checked={selected}
        onChange={() => onToggle(item.id)}
        disabled={unavailable}
        aria-describedby={atLimit ? "router-eval-import-limit" : undefined}
        className="mt-0.5"
      />
      <span className="min-w-0 flex-1">
        <span className="block truncate text-foreground">{item.name}</span>
        {item.description ? (
          <span className="mt-0.5 line-clamp-2 block text-xs text-muted-foreground">
            {item.description}
          </span>
        ) : null}
        <span className="mt-1 block text-[11px] text-muted-foreground">
          {formatScoreRange(item.min_score, item.max_score)} · {item.row_count}{" "}
          Rows
        </span>
      </span>
    </label>
  );
}

function SelectedEvalSection({
  evalId,
  name,
  item,
  disabled,
  onRemove,
  enabledModelCount,
  coverageLoading,
  coverageError,
  missing,
  imputationEnabled,
}: {
  evalId: string;
  name: string;
  item: EvalSummary | null;
  disabled?: boolean;
  onRemove: (evalId: string) => void;
  enabledModelCount: number;
  coverageLoading: boolean;
  coverageError: string | null;
  missing: MissingEvalScoreCoverage | null;
  imputationEnabled: boolean;
}) {
  return (
    <section className="px-4 py-3">
      <div className="flex items-start justify-between gap-2">
        <p className="min-w-0 break-words text-sm font-medium text-foreground">
          {name}
        </p>
        <button
          type="button"
          onClick={() => onRemove(evalId)}
          disabled={disabled}
          aria-label={`Remove ${name}`}
          className="-m-0.5 shrink-0 p-0.5 text-muted-foreground transition-colors hover:text-foreground disabled:cursor-not-allowed disabled:opacity-50"
        >
          <X className="h-3.5 w-3.5" />
        </button>
      </div>
      {item?.description ? (
        <p className="mt-1 line-clamp-1 text-xs text-muted-foreground">
          {item.description}
        </p>
      ) : null}
      {item ? (
        <p className="mt-1.5 text-[11px] text-muted-foreground">
          {formatScoreRange(item.min_score, item.max_score)} · {item.row_count}{" "}
          Rows
          {item.source_name ? ` · ${item.source_name}` : ""}
        </p>
      ) : null}
      <EvalCoverageStatus
        enabledModelCount={enabledModelCount}
        loading={coverageLoading}
        error={coverageError}
        missing={missing}
        imputationEnabled={imputationEnabled}
      />
    </section>
  );
}

function EvalCoverageStatus({
  enabledModelCount,
  loading,
  error,
  missing,
  imputationEnabled,
}: {
  enabledModelCount: number;
  loading: boolean;
  error: string | null;
  missing: MissingEvalScoreCoverage | null;
  imputationEnabled: boolean;
}) {
  if (enabledModelCount === 0) {
    return (
      <p className="mt-2 text-xs text-muted-foreground">
        Enable models to check score coverage.
      </p>
    );
  }
  if (error) {
    return (
      <p className="mt-2 text-xs text-destructive">
        Could not load eval score coverage: {error}
      </p>
    );
  }
  if (loading) {
    return (
      <p className="mt-2 text-xs text-muted-foreground" aria-live="polite">
        Checking Model Coverage…
      </p>
    );
  }
  if (missing === null) {
    return (
      <p className="mt-2 inline-flex items-center gap-1.5 text-xs text-brand">
        <Check className="h-3.5 w-3.5" aria-hidden="true" />
        Full Model Coverage
      </p>
    );
  }
  const unscoredCount = missing.models.filter(
    (model) => !model.modelHasScores,
  ).length;
  const gapCount = missing.models.filter(
    (model) => model.modelHasScores && model.thinkingLevels.length > 0,
  ).length;
  const interpolatedCount = missing.models.filter(
    (model) =>
      model.modelHasScores &&
      model.thinkingLevels.length === 0 &&
      model.imputableThinkingLevels.length > 0,
  ).length;
  const parts: string[] = [];
  if (unscoredCount > 0) {
    parts.push(`${unscoredCount} Unscored Model${unscoredCount === 1 ? "" : "s"}`);
  }
  if (gapCount > 0) {
    parts.push(`${gapCount} Level Gap${gapCount === 1 ? "" : "s"}`);
  }
  if (interpolatedCount > 0) {
    parts.push(
      `${interpolatedCount} Interpolated Model${interpolatedCount === 1 ? "" : "s"}`,
    );
  }
  return (
    <div className="mt-2">
      <p className="inline-flex items-center gap-1.5 text-xs text-brand">
        <TriangleAlert className="h-3.5 w-3.5" aria-hidden="true" />
        <span>{parts.join(" · ")}</span>
      </p>
      <RouterEvalCoverageDetails
        missing={missing.models}
        imputationEnabled={imputationEnabled}
      />
    </div>
  );
}

function HeaderTabButton({
  active,
  onClick,
  children,
}: {
  active: boolean;
  onClick: () => void;
  children: ReactNode;
}) {
  return (
    <button
      type="button"
      onClick={onClick}
      className={`relative flex h-full items-center text-sm font-medium leading-none transition-colors after:absolute after:inset-x-0 after:bottom-0 after:h-0.5 ${
        active
          ? "text-foreground after:bg-brand"
          : "text-muted-foreground after:bg-transparent hover:text-foreground"
      }`}
    >
      {children}
    </button>
  );
}

function EvalScoreImputationToggle({
  checked,
  onCheckedChange,
  disabled,
}: {
  checked: boolean;
  onCheckedChange: (next: boolean) => void;
  disabled?: boolean;
}) {
  return (
    <div className="flex items-center gap-2 border border-border bg-muted/20 px-3 py-2">
      <Checkbox
        checked={checked}
        onChange={() => onCheckedChange(!checked)}
        disabled={disabled}
        id="router-eval-score-imputation"
        aria-labelledby="router-eval-score-imputation-label"
      />
      <label
        htmlFor="router-eval-score-imputation"
        className="inline-flex items-center gap-1.5 text-sm font-medium text-foreground"
      >
        <span id="router-eval-score-imputation-label">Impute Missing Scores</span>
        <HelpTooltip label="Impute Missing Scores Help">
          When a model and thinking level has no score and no generic “Any”
          score, fill it by linear interpolation between the two known levels
          that bracket the requested one. Models with only one known level, or
          none, stay empty.
        </HelpTooltip>
      </label>
    </div>
  );
}

import { useMemo, useState } from "react";
import { Search, X } from "lucide-react";
import { createThinkingLevelRatios } from "@mupt-ai/dari-router/eval-score-imputation";
import { HelpTooltip } from "@/components/EvalFormSections";
import { Checkbox } from "@/components/ui/checkbox";
import { Input } from "@/components/ui/input";
import {
  Tooltip,
  TooltipContent,
  TooltipProvider,
  TooltipTrigger,
} from "@/components/ui/tooltip";
import { useEvalScoreCoverage } from "@/hooks/useEvalScoreCoverage";
import type { EvalSummary } from "@/lib/auth";
import {
  resolveEvalScore,
  toRouterImputationEvals,
  type EvalScoreCoverageByEval,
  type ResolvedEvalScore,
  type ThinkingLevelRatios,
} from "@/lib/evalScoreCoverage";
import { formatScore, formatScoreRange } from "@/lib/evalScoreRange";
import {
  thinkingLevelLabel,
  type ReasoningEffort,
} from "@/lib/reasoning";
import { shortModelName } from "@/routes/routerModels";

const ROUTER_EVAL_IMPORTS_MAX_COUNT = 10;

type EvalTab = "your" | "public";

type ScoreColumn = {
  modelId: string;
  level: ReasoningEffort;
};

type EvalRow = {
  item: EvalSummary;
  scores: Array<ResolvedEvalScore | null>;
  coverage: number;
};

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
  const evalIds = useMemo(() => evals.map((item) => item.id), [evals]);
  const modelIds = useMemo(
    () => Object.keys(modelThinkingLevels),
    [modelThinkingLevels],
  );
  const { scoreCoverage, imputationReferences, error } = useEvalScoreCoverage(
    organizationId,
    modelIds,
    evalIds.length > 0,
  );

  const scoreRanges = useMemo(
    () =>
      Object.fromEntries(
        evals.map((item) => [
          item.id,
          { minScore: item.min_score, maxScore: item.max_score },
        ]),
      ),
    [evals],
  );
  const thinkingLevelRatios = useMemo(() => {
    const calibrationCoverage: EvalScoreCoverageByEval = Object.fromEntries(
      (imputationReferences ?? []).map((item) => [item.id, item.scores]),
    );
    const calibrationRanges: Record<string, { minScore: number; maxScore: number }> =
      Object.fromEntries(
        (imputationReferences ?? []).map((item) => [item.id, item.range]),
      );
    for (const evalId of selected) {
      calibrationCoverage[evalId] = scoreCoverage?.[evalId] ?? [];
      if (scoreRanges[evalId] !== undefined) {
        calibrationRanges[evalId] = scoreRanges[evalId];
      }
    }
    return createThinkingLevelRatios(
      toRouterImputationEvals(calibrationCoverage, calibrationRanges),
    );
  }, [imputationReferences, scoreCoverage, scoreRanges, selected]);
  const columns = useMemo(
    () =>
      buildScoreColumns(
        modelThinkingLevels,
        evals,
        scoreCoverage,
        evalScoreImputation,
        thinkingLevelRatios,
      ),
    [
      evalScoreImputation,
      evals,
      modelThinkingLevels,
      scoreCoverage,
      thinkingLevelRatios,
    ],
  );

  const rows = useMemo(() => {
    const normalizedQuery = query.trim().toLowerCase();
    const organizationEval = activeTab === "your";
    return evals
      .filter((item) => (item.organization_id !== null) === organizationEval)
      .filter((item) => {
        if (!normalizedQuery) return true;
        return [item.name, item.description, item.source_name].some((text) =>
          text?.toLowerCase().includes(normalizedQuery),
        );
      })
      .map((item, originalIndex): EvalRow & { originalIndex: number } => {
        const scores = columns.map((column) =>
          resolveEvalScore(
            scoreCoverage?.[item.id] ?? [],
            column.modelId,
            column.level,
            {
              impute: evalScoreImputation,
              minScore: item.min_score,
              maxScore: item.max_score,
              ratios: thinkingLevelRatios,
            },
          ),
        );
        return {
          item,
          scores,
          coverage: scores.filter(Boolean).length,
          originalIndex,
        };
      })
      .sort(
        (a, b) =>
          b.coverage - a.coverage ||
          a.item.name.localeCompare(b.item.name) ||
          a.originalIndex - b.originalIndex,
      );
  }, [
    activeTab,
    columns,
    evalScoreImputation,
    evals,
    query,
    scoreCoverage,
    thinkingLevelRatios,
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

  const loading = evalIds.length > 0 && scoreCoverage === null && error === null;
  const imputedScoreCount = rows.reduce(
    (count, row) => count + row.scores.filter((score) => score?.imputed).length,
    0,
  );

  return (
    <div className="space-y-3">
      <div className="flex items-start justify-between gap-3">
        <div>
          <div className="text-sm font-medium">Benchmarks</div>
          <p className="mt-1 text-sm text-muted-foreground">
            Evals are benchmark scorecards that tell Dari what “good” looks like
            for your work. Add or remove any benchmark from the preset above.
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
          Selection limit reached. Deselect an eval to add another.
        </p>
      ) : null}

      {value.length > 0 ? (
        <div
          className="flex flex-wrap items-center gap-1.5"
          role="group"
          aria-label="Selected Evals"
        >
          <span className="text-[11px] font-medium uppercase tracking-widest text-muted-foreground">
            Selected
          </span>
          {value.map((evalId) => {
            const selectedEval = evals.find((item) => item.id === evalId);
            const label = selectedEval?.name ?? evalId;
            return (
              <span
                key={evalId}
                className="inline-flex max-w-64 items-center gap-1 rounded-sm border border-border bg-muted px-2 py-0.5 text-xs text-foreground"
              >
                <span className="truncate">{label}</span>
                <button
                  type="button"
                  onClick={() => toggle(evalId)}
                  disabled={disabled}
                  aria-label={`Deselect ${label}`}
                  className="shrink-0 rounded-sm p-0.5 text-muted-foreground transition-colors hover:bg-background hover:text-destructive disabled:cursor-not-allowed disabled:opacity-50"
                >
                  <X className="h-3 w-3" aria-hidden="true" />
                </button>
              </span>
            );
          })}
        </div>
      ) : null}

      <EvalScoreImputationToggle
        checked={evalScoreImputation}
        onCheckedChange={onEvalScoreImputationChange}
        disabled={disabled}
      />

      <div className="border border-border">
        <div className="flex h-11 items-center justify-between gap-3 border-b border-border bg-background px-3">
          <div className="flex h-full items-center gap-6">
            <HeaderTabButton
              active={activeTab === "your"}
              onClick={() => setActiveTab("your")}
            >
              Your Evals
            </HeaderTabButton>
            <HeaderTabButton
              active={activeTab === "public"}
              onClick={() => setActiveTab("public")}
            >
              Public Evals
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

        {Object.keys(modelThinkingLevels).length === 0 ? (
          <p className="p-3 text-sm text-muted-foreground">
            Select models in the previous step to compare eval scores.
          </p>
        ) : error ? (
          <p className="p-3 text-sm text-destructive">
            Could not load eval scores: {error}
          </p>
        ) : loading ? (
          <p className="p-3 text-sm text-muted-foreground" aria-live="polite">
            Loading Eval Scores…
          </p>
        ) : rows.length === 0 ? (
          <p className="p-3 text-sm text-muted-foreground">
            {query.trim() ? `No matches for “${query.trim()}”.` : `No ${activeTab === "your" ? "Your" : "Public"} Evals are available yet.`}
          </p>
        ) : (
          <EvalScoreTable
            rows={rows}
            columns={columns}
            selected={selected}
            disabled={disabled}
            limitReached={importLimitReached}
            onToggle={toggle}
          />
        )}
      </div>
      <p className="text-[11px] text-muted-foreground">
        Evals and model columns are ordered by score coverage. {evalScoreImputation
          ? imputedScoreCount > 0
            ? `${imputedScoreCount} estimated score${imputedScoreCount === 1 ? "" : "s"} shown in amber with ≈.`
            : "No scores can be estimated for this model selection."
          : "Turn on Impute Missing Scores to fill gaps."}
      </p>
    </div>
  );
}

function EvalScoreTable({
  rows,
  columns,
  selected,
  disabled,
  limitReached,
  onToggle,
}: {
  rows: EvalRow[];
  columns: ScoreColumn[];
  selected: ReadonlySet<string>;
  disabled?: boolean;
  limitReached: boolean;
  onToggle: (evalId: string) => void;
}) {
  const modelGroups = useMemo(() => {
    const groups: Array<{ modelId: string; count: number }> = [];
    for (const column of columns) {
      const last = groups.at(-1);
      if (last?.modelId === column.modelId) last.count += 1;
      else groups.push({ modelId: column.modelId, count: 1 });
    }
    return groups;
  }, [columns]);

  return (
    <TooltipProvider delayDuration={150}>
      <div className="max-h-[32rem] overflow-auto">
        <table className="w-full min-w-max border-separate border-spacing-0 text-xs">
          <thead className="sticky top-0 z-20">
            <tr>
              <th
                rowSpan={2}
                className="relative sticky left-0 z-[60] w-10 border-b border-r border-border !bg-muted px-3 py-2"
              >
                <span className="sr-only">Selected</span>
              </th>
              <th
                rowSpan={2}
                className="relative sticky left-10 z-[60] w-64 min-w-64 max-w-64 overflow-hidden border-b border-r border-border !bg-muted px-3 py-2 text-left text-[10px] font-medium uppercase tracking-widest text-muted-foreground"
              >
                Eval
              </th>
              <th
                rowSpan={2}
                className="min-w-20 border-b border-r border-border bg-muted px-2 py-2 text-[10px] font-medium uppercase tracking-widest text-muted-foreground"
              >
                Coverage
              </th>
              {modelGroups.map((group) => (
                <th
                  key={group.modelId}
                  colSpan={group.count}
                  className="border-b border-l-2 border-border border-l-brand/30 bg-muted px-2 py-2 text-[10px] font-medium uppercase tracking-widest text-foreground"
                >
                  {shortModelName(group.modelId)}
                </th>
              ))}
            </tr>
            <tr>
              {columns.map((column, index) => (
                <th
                  key={`${column.modelId}:${column.level}`}
                  className={`min-w-16 border-b border-r border-border bg-muted px-2 py-1.5 text-[10px] font-medium uppercase tracking-widest text-muted-foreground ${
                    index === 0 || columns[index - 1]?.modelId !== column.modelId
                      ? "border-l-2 border-l-brand/30"
                      : ""
                  }`}
                >
                  {thinkingLevelLabel(column.level)}
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {rows.map((row) => {
              const isSelected = selected.has(row.item.id);
              const unavailable = disabled || (!isSelected && limitReached);
              return (
                <tr key={row.item.id} className="group">
                  <td
                    className={`relative sticky left-0 z-[50] border-b border-r border-border px-3 py-2 group-hover:bg-muted ${
                      isSelected ? "bg-muted" : "bg-background"
                    }`}
                  >
                    <Checkbox
                      checked={isSelected}
                      onChange={() => onToggle(row.item.id)}
                      disabled={unavailable}
                      aria-label={`${isSelected ? "Deselect" : "Select"} ${row.item.name}`}
                      aria-describedby={
                        !isSelected && limitReached
                          ? "router-eval-import-limit"
                          : undefined
                      }
                    />
                  </td>
                  <td
                    className={`relative sticky left-10 z-[50] w-64 min-w-64 max-w-64 overflow-hidden border-b border-r border-border px-3 py-2 group-hover:bg-muted ${
                      isSelected ? "bg-muted" : "bg-background"
                    }`}
                  >
                    <Tooltip>
                      <TooltipTrigger asChild>
                        <button
                          type="button"
                          onClick={() => {
                            if (!unavailable) onToggle(row.item.id);
                          }}
                          aria-disabled={unavailable}
                          className={`block max-w-full truncate text-left font-medium underline decoration-border decoration-dotted underline-offset-4 ${
                            unavailable
                              ? "cursor-not-allowed text-muted-foreground"
                              : "text-foreground"
                          }`}
                        >
                          {row.item.name}
                        </button>
                      </TooltipTrigger>
                      <TooltipContent
                        side="right"
                        align="start"
                        avoidCollisions
                        collisionPadding={12}
                        className="z-[9999] max-w-sm border-brand px-3 py-2 text-xs leading-relaxed"
                      >
                        <p>{row.item.description || "No description provided."}</p>
                        <p className="mt-1 text-muted-foreground">
                          {formatScoreRange(row.item.min_score, row.item.max_score)} ·{" "}
                          {row.item.row_count} Rows
                          {row.item.source_name ? ` · ${row.item.source_name}` : ""}
                        </p>
                      </TooltipContent>
                    </Tooltip>
                  </td>
                  <td
                    className={`border-b border-r border-border px-2 py-2 text-center font-medium text-brand group-hover:bg-muted ${
                      isSelected ? "bg-muted" : "bg-background"
                    }`}
                  >
                    {row.coverage}/{columns.length}
                  </td>
                  {row.scores.map((score, index) => (
                    <td
                      key={`${columns[index].modelId}:${columns[index].level}`}
                      className={`border-b border-r border-border px-2 py-2 text-center tabular-nums group-hover:bg-muted ${
                        index === 0 ||
                        columns[index - 1]?.modelId !== columns[index].modelId
                          ? "border-l-2 border-l-brand/30"
                          : ""
                      } ${isSelected ? "bg-muted" : "bg-background"} ${
                        score?.imputed
                          ? "text-brand"
                          : score
                            ? "text-foreground"
                            : "text-muted-foreground/40"
                      }`}
                      title={score?.sourceModelId
                        ? `Estimated from ${score.sourceModelId}`
                        : undefined}
                      aria-label={score?.sourceModelId
                        ? `Estimated from ${score.sourceModelId}: ${formatScore(score.score)}`
                        : undefined}
                    >
                      {score
                        ? `${score.imputed ? "≈" : ""}${formatScore(score.score)}`
                        : "·"}
                    </td>
                  ))}
                </tr>
              );
            })}
          </tbody>
        </table>
      </div>
    </TooltipProvider>
  );
}

function buildScoreColumns(
  modelThinkingLevels: Readonly<Record<string, readonly ReasoningEffort[]>>,
  evals: readonly EvalSummary[],
  scoreCoverage: EvalScoreCoverageByEval | null,
  impute: boolean,
  thinkingLevelRatios: ThinkingLevelRatios,
): ScoreColumn[] {
  return Object.entries(modelThinkingLevels)
    .map(([modelId, levels], originalIndex) => ({
      modelId,
      levels,
      originalIndex,
      coverage: evals.reduce(
        (count, item) =>
          count +
          levels.filter((level) =>
            resolveEvalScore(scoreCoverage?.[item.id] ?? [], modelId, level, {
              impute,
              minScore: item.min_score,
              maxScore: item.max_score,
              ratios: thinkingLevelRatios,
            }),
          ).length,
        0,
      ),
    }))
    .sort(
      (a, b) =>
        b.coverage - a.coverage ||
        a.originalIndex - b.originalIndex ||
        a.modelId.localeCompare(b.modelId),
    )
    .flatMap(({ modelId, levels }) =>
      levels.map((level) => ({ modelId, level })),
    );
}

function HeaderTabButton({
  active,
  onClick,
  children,
}: {
  active: boolean;
  onClick: () => void;
  children: React.ReactNode;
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
          score, estimate it from thinking-level relationships learned only
          within the model owner's provider (for example, OpenAI or Anthropic),
          across imported and public reference evals. If that is unavailable, use a
          score from an explicitly mapped previous model version on the same
          eval. Estimates never assume higher thinking is worse; measured scores
          stay unchanged. Conflicting measured bounds and models without either
          source stay empty.
        </HelpTooltip>
      </label>
    </div>
  );
}

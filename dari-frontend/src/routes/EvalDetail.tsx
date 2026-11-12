import {
  useEffect,
  useMemo,
  useState,
  type ChangeEvent,
  type FormEvent,
  type ReactNode,
} from "react";
import { Link, useNavigate, useOutletContext, useParams } from "react-router-dom";
import { ArrowLeft, ExternalLink, Save, Trash2, Upload } from "lucide-react";

import { EvalCsvMissingRouterModelsWarning } from "@/components/EvalCsvMissingRouterModelsWarning";
import {
  EvalScoreRangeLabel,
  EvalSectionHeader,
  HelpTooltip,
} from "@/components/EvalFormSections";
import { EvalResultsChart } from "@/components/EvalResultsChart";
import { EvalResultsTable } from "@/components/EvalResultsTable";
import { Button } from "@/components/ui/button";
import { ConfirmDialog } from "@/components/ui/confirm-dialog";
import { Input } from "@/components/ui/input";
import { Separator } from "@/components/ui/separator";
import { useRouterModelCatalog } from "@/hooks/useRouterModelCatalog";
import {
  appendEvalScores,
  deleteEval,
  getEval,
  replaceEvalScores,
  updateEval,
  type Eval,
} from "@/lib/auth";
import {
  EVAL_SCORE_MAX_ROWS,
  missingRouterModelsForScores,
  readEvalScoreCsvFile,
} from "@/lib/evalCsv";
import { evalResultRows } from "@/lib/evalResults";
import { sourceHost } from "@/lib/evalSourceGroups";
import { formatScoreRange, parseEvalScoreRange } from "@/lib/evalScoreRange";
import { errorMessage, formatDate } from "@/lib/utils";
import type { AppContext } from "@/routes/AppLayout";

export default function EvalDetail() {
  const { evalId } = useParams();
  const ctx = useOutletContext<AppContext>();
  const navigate = useNavigate();
  const [evalCard, setEvalCard] = useState<Eval | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [name, setName] = useState("");
  const [description, setDescription] = useState("");
  const [minScore, setMinScore] = useState("");
  const [maxScore, setMaxScore] = useState("");
  const [saving, setSaving] = useState(false);
  const [saveError, setSaveError] = useState<string | null>(null);
  const [importing, setImporting] = useState(false);
  const [importMessage, setImportMessage] = useState<string | null>(null);
  const {
    groups: modelGroups,
    models: routerModels,
    error: modelCatalogError,
  } = useRouterModelCatalog(ctx.currentOrg.id);
  const [deleteOpen, setDeleteOpen] = useState(false);
  const [deleting, setDeleting] = useState(false);
  const [deleteError, setDeleteError] = useState<string | null>(null);
  // The chart point under the pointer, the table row under the pointer, and the rows of the
  // vendor chip the chart highlights: each marks the same setting in the other view.
  const [activeId, setActiveId] = useState<string | null>(null);
  const [rowId, setRowId] = useState<string | null>(null);
  const [highlighted, setHighlighted] = useState<ReadonlySet<string> | null>(null);

  useEffect(() => {
    if (!evalId) return;
    let cancelled = false;
    setEvalCard(null);
    setError(null);
    setSaveError(null);
    setImportMessage(null);
    getEval(ctx.currentOrg.id, evalId)
      .then((item) => {
        if (cancelled) return;
        setEvalCard(item);
        setName(item.name);
        setDescription(item.description ?? "");
        setMinScore(String(item.min_score));
        setMaxScore(String(item.max_score));
      })
      .catch((e) => {
        if (!cancelled) setError(errorMessage(e));
      });
    return () => {
      cancelled = true;
    };
  }, [ctx.currentOrg.id, evalId]);

  const editable = evalCard?.organization_id === ctx.currentOrg.id;
  const scoreRange = parseEvalScoreRange(minScore, maxScore);
  const scoreRangeChanged = evalCard
    ? scoreRange?.min_score !== evalCard.min_score ||
      scoreRange?.max_score !== evalCard.max_score
    : false;
  const hasChanges = evalCard
    ? name.trim() !== evalCard.name ||
      (description.trim() || null) !== (evalCard.description ?? null) ||
      scoreRangeChanged
    : false;
  // Deprecated models keep their scores but are not shown, as on the Models page.
  const currentModels = useMemo(
    () => routerModels.filter((model) => !model.deprecated),
    [routerModels],
  );
  const modelsById = useMemo(
    () =>
      modelGroups === null
        ? null
        : new Map(currentModels.map((model) => [model.id, model])),
    [modelGroups, currentModels],
  );
  const rows = useMemo(
    () =>
      evalCard && modelsById !== null
        ? evalResultRows(
            evalCard.scores.filter((score) => modelsById.has(score.model_id)),
            (modelId) => modelsById.get(modelId)?.display_name ?? modelId,
          )
        : [],
    [evalCard, modelsById],
  );
  const pricedCount = rows.filter((row) => row.cost !== null).length;
  // New rows mean new score IDs: drop marks that point at the old ones.
  const rowsKey = rows.map((row) => row.id).join();
  useEffect(() => {
    setActiveId(null);
    setRowId(null);
    setHighlighted(null);
  }, [rowsKey]);
  const modelCatalogLoading = Boolean(evalCard) && modelGroups === null;
  // Only the org's own scorecards can be filled in, so only they report missing models.
  const missingRouterModels =
    editable && evalCard.scores.length > 0 && modelGroups !== null
      ? missingRouterModelsForScores(evalCard.scores, currentModels)
      : [];

  async function handleSave(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!evalCard || !editable || !name.trim() || !scoreRange) return;
    setSaving(true);
    setSaveError(null);
    try {
      const updated = await updateEval(ctx.currentOrg.id, evalCard.id, {
        name: name.trim(),
        description: description.trim() || null,
        min_score: scoreRange.min_score,
        max_score: scoreRange.max_score,
      });
      setEvalCard(updated);
      setName(updated.name);
      setDescription(updated.description ?? "");
      setMinScore(String(updated.min_score));
      setMaxScore(String(updated.max_score));
    } catch (e) {
      setSaveError(errorMessage(e));
    } finally {
      setSaving(false);
    }
  }

  async function handleScoresFile(
    event: ChangeEvent<HTMLInputElement>,
    mode: "replace" | "append",
  ) {
    const input = event.currentTarget;
    const file = input.files?.[0];
    if (!file || !evalCard || !editable) return;
    setImporting(true);
    setSaveError(null);
    setImportMessage(null);
    try {
      const scores = await readEvalScoreCsvFile(file);
      const appendWouldExceedLimit =
        mode === "append" && evalCard.row_count + scores.length > EVAL_SCORE_MAX_ROWS;
      if (appendWouldExceedLimit) {
        throw new Error(
          `Appending ${scores.length} rows would exceed the ${EVAL_SCORE_MAX_ROWS.toLocaleString()} row limit. Replace the CSV or remove rows before appending.`,
        );
      }
      const updated =
        mode === "replace"
          ? await replaceEvalScores(ctx.currentOrg.id, evalCard.id, scores)
          : await appendEvalScores(ctx.currentOrg.id, evalCard.id, scores);
      setEvalCard(updated);
      setImportMessage(
        `${mode === "replace" ? "Replaced" : "Appended"} ${scores.length} score rows from ${file.name}.`,
      );
    } catch (e) {
      setSaveError(errorMessage(e));
    } finally {
      setImporting(false);
      input.value = "";
    }
  }

  async function handleDelete() {
    if (!evalCard || !editable) return;
    setDeleting(true);
    setDeleteError(null);
    try {
      await deleteEval(ctx.currentOrg.id, evalCard.id);
      navigate("/evals");
    } catch (e) {
      setDeleteError(errorMessage(e));
      setDeleting(false);
    }
  }

  if (error) return <div className="px-6 py-6 text-sm text-muted-foreground">{error}</div>;
  if (!evalCard) return <div className="px-6 py-6 text-sm text-muted-foreground">Loading…</div>;

  const host = evalCard.source_url ? sourceHost(evalCard.source_url) : null;

  return (
    <div className="space-y-8 px-6 py-6">
      <div>
        <Link
          to="/evals"
          className="mb-4 inline-flex items-center gap-1.5 text-sm text-muted-foreground hover:text-foreground"
        >
          <ArrowLeft className="h-4 w-4" />
          Evals
        </Link>
        <div className="flex flex-wrap items-baseline gap-x-3 gap-y-1">
          <h1 className="min-w-0 break-words text-xl font-medium">{evalCard.name}</h1>
          {evalCard.source_url ? (
            <a
              href={evalCard.source_url}
              target="_blank"
              rel="noreferrer"
              aria-label={`Open ${evalCard.name} Source`}
              className="inline-flex items-center gap-1.5 text-xs text-muted-foreground hover:text-brand"
            >
              {host ?? evalCard.source_name ?? "Source"}
              <ExternalLink className="h-3 w-3" />
            </a>
          ) : null}
        </div>
        {evalCard.description ? (
          <p className="mt-2 text-sm text-muted-foreground">
            {evalCard.description}
          </p>
        ) : null}
        <dl className="mt-3 flex flex-wrap gap-x-6 gap-y-1 text-xs text-muted-foreground">
          <Meta label="Source">{evalCard.source_name ?? "Your Eval"}</Meta>
          <Meta label="Models">{evalCard.models.length}</Meta>
          <Meta label="Range">
            {formatScoreRange(evalCard.min_score, evalCard.max_score)}
          </Meta>
          <Meta label="Updated">{formatDate(evalCard.updated_at)}</Meta>
        </dl>
      </div>

      {modelCatalogError ? (
        <Notice>Scores Unavailable: {modelCatalogError}</Notice>
      ) : modelCatalogLoading ? (
        <Notice>Loading Catalog Models…</Notice>
      ) : (
        <>
          {pricedCount >= 2 ? (
            <section className="space-y-3">
              <h2 className="text-sm font-medium">Score vs Cost per Task</h2>
              <div className="border border-border bg-card p-2">
                <EvalResultsChart
                  key={rowsKey}
                  rows={rows}
                  minScore={evalCard.min_score}
                  maxScore={evalCard.max_score}
                  selectedId={rowId}
                  onActiveChange={setActiveId}
                  onHighlightChange={setHighlighted}
                />
              </div>
              {pricedCount < rows.length ? (
                <p className="text-xs text-muted-foreground">
                  {rows.length - pricedCount} of {rows.length} scores have no
                  published cost per task and appear only in the table.
                </p>
              ) : null}
            </section>
          ) : null}

          <section className="space-y-3">
            <div className="flex flex-wrap items-center justify-between gap-3">
              <h2 className="inline-flex items-center gap-1.5 text-sm font-medium">
                All Models
                {editable ? (
                  <HelpTooltip label="Score CSV Help">
                    CSV header must start with <code>model_id,score</code>. Optional
                    columns: <code>thinking_level</code> and <code>notes</code>.
                  </HelpTooltip>
                ) : null}
              </h2>
              {editable ? (
                <div className="flex flex-wrap items-center gap-2">
                  {scoreRangeChanged ? (
                    <span className="text-xs text-muted-foreground">
                      Save the score range before uploading scores.
                    </span>
                  ) : null}
                  <ScoreUploadButton
                    id="replace-scores-csv"
                    label="Replace CSV"
                    disabled={importing || scoreRangeChanged || !scoreRange}
                    onChange={(event) => handleScoresFile(event, "replace")}
                  />
                  <ScoreUploadButton
                    id="append-scores-csv"
                    label="Append CSV"
                    disabled={importing || scoreRangeChanged || !scoreRange}
                    onChange={(event) => handleScoresFile(event, "append")}
                  />
                </div>
              ) : null}
            </div>
            {importMessage ? (
              <div className="rounded-md border border-brand/40 bg-brand/10 p-3 text-sm">
                {importMessage}
              </div>
            ) : null}
            <EvalCsvMissingRouterModelsWarning
              missingModels={missingRouterModels}
              collapsible
              defaultExpanded={false}
            />
            {rows.length > 0 ? (
              <EvalResultsTable
                rows={rows}
                minScore={evalCard.min_score}
                maxScore={evalCard.max_score}
                activeId={activeId ?? rowId}
                highlighted={highlighted}
                onRowHover={setRowId}
              />
            ) : (
              <Notice>
                {evalCard.scores.length > 0
                  ? "No score rows match the current model catalog."
                  : "No Score Rows Yet."}
              </Notice>
            )}
          </section>
        </>
      )}

      {saveError ? (
        <div className="rounded-md border border-destructive/50 bg-destructive/10 p-3 text-sm">
          {saveError}
        </div>
      ) : null}

      {editable ? (
        <section>
          <Separator className="mb-6" />
          <form onSubmit={handleSave} className="max-w-3xl space-y-4">
            <div className="flex items-start justify-between gap-4">
              <EvalSectionHeader
                title="Settings"
                help="Rename this eval or change its score range."
              />
              {hasChanges ? (
                <Button
                  type="submit"
                  size="sm"
                  disabled={saving || !name.trim() || !scoreRange}
                  className="shrink-0"
                >
                  {saving ? (
                    "Saving…"
                  ) : (
                    <>
                      <Save className="mr-1 h-4 w-4" />
                      Save
                    </>
                  )}
                </Button>
              ) : null}
            </div>
            <Field label="Name">
              <Input
                value={name}
                onChange={(event) => setName(event.target.value)}
                disabled={saving}
              />
            </Field>
            <div className="grid gap-4 md:grid-cols-2">
              <Field label={<EvalScoreRangeLabel>Minimum Score</EvalScoreRangeLabel>}>
                <Input
                  type="number"
                  value={minScore}
                  onChange={(event) => setMinScore(event.target.value)}
                  disabled={saving}
                />
              </Field>
              <Field label={<EvalScoreRangeLabel>Maximum Score</EvalScoreRangeLabel>}>
                <Input
                  type="number"
                  value={maxScore}
                  onChange={(event) => setMaxScore(event.target.value)}
                  disabled={saving}
                />
              </Field>
            </div>
            <Field label="Description">
              <textarea
                value={description}
                onChange={(event) => setDescription(event.target.value)}
                disabled={saving}
                rows={3}
                className="min-h-20 w-full resize-y rounded-md border border-input bg-background px-3 py-2 text-sm outline-none transition-colors placeholder:text-faint focus-visible:border-ring focus-visible:ring-1 focus-visible:ring-ring disabled:cursor-not-allowed disabled:opacity-50"
              />
            </Field>
          </form>
          <Separator className="my-6" />
          <EvalSectionHeader
            title="Danger Zone"
            help="Deletes this eval scorecard for your organization."
          />
          <Button
            type="button"
            variant="destructive"
            size="sm"
            onClick={() => setDeleteOpen(true)}
          >
            <Trash2 className="mr-2 h-3.5 w-3.5" />
            Delete Eval
          </Button>
        </section>
      ) : null}

      <ConfirmDialog
        open={deleteOpen}
        onOpenChange={(open) => {
          if (!deleting) {
            setDeleteOpen(open);
            if (!open) setDeleteError(null);
          }
        }}
        title={`Delete ${evalCard.name}?`}
        description="This removes the eval scorecard from your organization."
        confirmLabel="Delete"
        cancelLabel="Cancel"
        variant="destructive"
        confirming={deleting}
        onConfirm={handleDelete}
        error={deleteError}
      />
    </div>
  );
}

function Meta({ label, children }: { label: string; children: ReactNode }) {
  return (
    <div className="flex items-baseline gap-1.5">
      <dt className="text-faint">{label}</dt>
      <dd className="text-foreground">{children}</dd>
    </div>
  );
}

function Notice({ children }: { children: ReactNode }) {
  return (
    <div className="border border-border bg-muted/20 p-4 text-sm text-muted-foreground">
      {children}
    </div>
  );
}

function Field({ label, children }: { label: ReactNode; children: ReactNode }) {
  return (
    <label className="block space-y-1.5 text-sm">
      <span className="text-muted-foreground">{label}</span>
      {children}
    </label>
  );
}

function ScoreUploadButton({
  id,
  label,
  disabled,
  onChange,
}: {
  id: string;
  label: string;
  disabled: boolean;
  onChange: (event: ChangeEvent<HTMLInputElement>) => void;
}) {
  return (
    <>
      <input
        id={id}
        type="file"
        accept=".csv,text/csv"
        onChange={onChange}
        disabled={disabled}
        className="sr-only"
      />
      <label
        htmlFor={id}
        aria-disabled={disabled}
        className={`inline-flex h-8 items-center rounded-md border border-input bg-background px-3 text-[13px] font-medium text-foreground ${
          disabled
            ? "cursor-not-allowed opacity-50"
            : "cursor-pointer hover:bg-accent hover:text-accent-foreground"
        }`}
      >
        <Upload className="mr-2 h-3.5 w-3.5" />
        {label}
      </label>
    </>
  );
}

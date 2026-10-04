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
} from "@/components/EvalFormSections";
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
import { formatScore as formatEvalScore, parseEvalScoreRange } from "@/lib/evalScoreRange";
import { errorMessage } from "@/lib/utils";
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
  const catalogModelIds = useMemo(
    () =>
      modelGroups === null
        ? null
        : new Set(routerModels.map((model) => model.id)),
    [modelGroups, routerModels],
  );
  const sortedScores =
    evalCard && catalogModelIds !== null
      ? evalCard.scores
          .filter((score) => catalogModelIds.has(score.model_id))
          .sort((left, right) => right.score - left.score)
      : [];
  const shouldCheckMissingRouterModels = Boolean(evalCard && evalCard.scores.length > 0);
  const modelCatalogLoading = shouldCheckMissingRouterModels && modelGroups === null;
  const missingRouterModels =
    shouldCheckMissingRouterModels && evalCard && modelGroups !== null
      ? missingRouterModelsForScores(evalCard.scores, routerModels)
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
    mode: "replace" | "append"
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
          `Appending ${scores.length} rows would exceed the ${EVAL_SCORE_MAX_ROWS.toLocaleString()} row limit. Replace the CSV or remove rows before appending.`
        );
      }
      const updated =
        mode === "replace"
          ? await replaceEvalScores(ctx.currentOrg.id, evalCard.id, scores)
          : await appendEvalScores(ctx.currentOrg.id, evalCard.id, scores);
      setEvalCard(updated);
      setImportMessage(
        `${mode === "replace" ? "Replaced" : "Appended"} ${scores.length} score rows from ${file.name}.`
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

  return (
    <div className="px-6 py-6">
      <Link
        to="/evals"
        className="mb-4 inline-flex items-center gap-1.5 text-sm text-muted-foreground hover:text-foreground"
      >
        <ArrowLeft className="h-4 w-4" />
        Evals
      </Link>

      <form id="eval-form" onSubmit={handleSave} className="contents" />

      <div className="sticky top-0 z-20 -mx-6 mb-6 flex items-start justify-between gap-4 border-b border-border bg-background/95 px-6 py-3 backdrop-blur supports-[backdrop-filter]:bg-background/80">
        <div className="min-w-0">
          <div className="flex items-center gap-2">
            <h1 className="truncate text-xl font-medium">{evalCard.name}</h1>
            {evalCard.source_url ? (
              <a
                href={evalCard.source_url}
                target="_blank"
                rel="noreferrer"
                aria-label={`Open ${evalCard.name} source benchmark`}
                className="inline-flex h-5 w-5 items-center justify-center text-muted-foreground hover:text-foreground"
              >
                <ExternalLink className="h-3.5 w-3.5" />
              </a>
            ) : null}
          </div>
          <p className="mt-1 font-mono text-xs text-muted-foreground">{evalCard.id}</p>
        </div>
        {editable && hasChanges ? (
          <Button
            type="submit"
            form="eval-form"
            size="sm"
            disabled={saving || !name.trim() || !scoreRange}
            className="shrink-0"
          >
            {saving ? "Saving…" : <><Save className="mr-1 h-4 w-4" />Save</>}
          </Button>
        ) : null}
      </div>

      <div>
        <EvalSectionHeader title="Scorecard" />
        {!editable && (
          <div className="mb-4 border border-border bg-muted/20 p-3 text-sm text-muted-foreground">
            Shared benchmarks are read-only. Create a new eval to upload or edit
            your own scores.
          </div>
        )}
        <div className="space-y-4">
          <Field label="Name">
            <Input
              form="eval-form"
              value={name}
              onChange={(event) => setName(event.target.value)}
              disabled={!editable || saving}
            />
          </Field>
          <div className="grid gap-4 md:grid-cols-2">
            <Field label={<EvalScoreRangeLabel>Minimum Score</EvalScoreRangeLabel>}>
              <Input
                form="eval-form"
                type="number"
                value={minScore}
                onChange={(event) => setMinScore(event.target.value)}
                disabled={!editable || saving}
              />
            </Field>
            <Field label={<EvalScoreRangeLabel>Maximum Score</EvalScoreRangeLabel>}>
              <Input
                form="eval-form"
                type="number"
                value={maxScore}
                onChange={(event) => setMaxScore(event.target.value)}
                disabled={!editable || saving}
              />
            </Field>
          </div>
          <Field label="Description">
            <textarea
              form="eval-form"
              value={description}
              onChange={(event) => setDescription(event.target.value)}
              disabled={!editable || saving}
              rows={3}
              className="min-h-20 w-full resize-y border border-input bg-background px-3 py-2 text-sm outline-none ring-offset-background placeholder:text-muted-foreground focus-visible:ring-1 focus-visible:ring-ring disabled:cursor-not-allowed disabled:opacity-50"
            />
          </Field>
        </div>

        <Separator className="my-6" />

        <EvalSectionHeader
          title="Scores"
          compact
          help={
            <>
              CSV header must start with <code>model_id,score</code>. Optional
              columns: <code>thinking_level</code> and <code>notes</code>.
            </>
          }
        />
        {editable && (
          <div className="mb-4 flex flex-wrap items-center gap-3">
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
            {scoreRangeChanged ? (
              <span className="text-xs text-muted-foreground">
                Save the score range before uploading scores.
              </span>
            ) : null}
          </div>
        )}
        {importMessage && (
          <div className="mb-4 border border-brand/40 bg-brand/10 p-3 text-sm">
            {importMessage}
          </div>
        )}
        {modelCatalogLoading && !modelCatalogError ? (
          <div className="mb-4 border border-border bg-muted/20 p-3 text-sm text-muted-foreground">
            Loading Catalog Models…
          </div>
        ) : null}
        {modelCatalogError ? (
          <div className="mb-4 border border-border bg-muted/20 p-3 text-sm text-muted-foreground">
            Scores Unavailable: {modelCatalogError}
          </div>
        ) : null}
        {!modelCatalogLoading && !modelCatalogError ? (
          <>
            <EvalCsvMissingRouterModelsWarning
              missingModels={missingRouterModels}
              className="mb-4"
              collapsible
              defaultExpanded={false}
            />
            <ScoresTable
              scores={sortedScores}
              rowCount={sortedScores.length}
              emptyMessage={
                evalCard.scores.length > 0
                  ? "No score rows match the current model catalog."
                  : "No Score Rows Yet."
              }
            />
          </>
        ) : null}

        {saveError && (
          <div className="mt-4 border border-destructive/50 bg-destructive/10 p-3 text-sm">
            {saveError}
          </div>
        )}

        {editable && (
          <>
            <Separator className="my-6" />
            <EvalSectionHeader
              title="Danger Zone"
              description="Deletes this eval scorecard for your organization."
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
          </>
        )}
      </div>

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
        className={`inline-flex h-9 items-center border border-input bg-background px-3 text-sm text-foreground ${
          disabled
            ? "cursor-not-allowed opacity-50"
            : "cursor-pointer hover:bg-accent hover:text-accent-foreground"
        }`}
      >
        <Upload className="mr-2 h-4 w-4" />
        {label}
      </label>
    </>
  );
}

function ScoresTable({
  scores,
  rowCount,
  emptyMessage,
}: {
  scores: Eval["scores"];
  rowCount: number;
  emptyMessage: string;
}) {
  if (scores.length === 0) {
    return (
      <div className="border border-border bg-muted/20 p-4 text-sm text-muted-foreground">
        {emptyMessage}
      </div>
    );
  }
  return (
    <div className="overflow-hidden border border-border">
      <table className="w-full text-left text-sm">
        <thead className="bg-muted/40 text-xs uppercase tracking-widest text-muted-foreground">
          <tr>
            <th className="w-16 px-3 py-2 font-medium">Rank</th>
            <th className="px-3 py-2 font-medium">Model</th>
            <th className="px-3 py-2 font-medium">Score</th>
            <th className="px-3 py-2 font-medium">Cost / Task</th>
            <th className="px-3 py-2 font-medium">Thinking</th>
            <th className="px-3 py-2 font-medium">Notes</th>
          </tr>
        </thead>
        <tbody>
          {scores.map((score, index) => (
            <tr key={score.id} className="border-t border-border">
              <td className="px-3 py-2 text-muted-foreground">#{index + 1}</td>
              <td className="px-3 py-2 font-mono text-xs">{score.model_id}</td>
              <td className="px-3 py-2">{formatEvalScore(score.score)}</td>
              <td className="px-3 py-2 text-muted-foreground">
                {typeof score.metadata_json.cost_per_task_usd === "number"
                  ? `${score.metadata_json.cost_per_task_estimated === true ? "≈" : ""}$${score.metadata_json.cost_per_task_usd.toFixed(4)}${score.metadata_json.cost_per_task_estimated === true ? " (Est.)" : ""}`
                  : "—"}
              </td>
              <td className="px-3 py-2 text-muted-foreground">
                {score.thinking_level ?? "Any"}
              </td>
              <td className="px-3 py-2 text-muted-foreground">{score.notes || "—"}</td>
            </tr>
          ))}
        </tbody>
      </table>
      <div className="border-t border-border px-3 py-2 text-xs text-muted-foreground">
        {rowCount} Score Rows
      </div>
    </div>
  );
}

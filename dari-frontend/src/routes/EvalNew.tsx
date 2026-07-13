import { useState, type ChangeEvent, type FormEvent, type ReactNode } from "react";
import { Link, useNavigate, useOutletContext } from "react-router-dom";
import { ArrowLeft, Plus, Upload } from "lucide-react";

import { EvalCsvMissingRouterModelsWarning } from "@/components/EvalCsvMissingRouterModelsWarning";
import {
  EvalScoreRangeLabel,
  EvalSectionHeader,
} from "@/components/EvalFormSections";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Separator } from "@/components/ui/separator";
import { useRouterModelCatalog } from "@/hooks/useRouterModelCatalog";
import { createEval, type EvalScoreInput } from "@/lib/auth";
import {
  DEFAULT_EVAL_MAX_SCORE,
  DEFAULT_EVAL_MIN_SCORE,
  parseEvalScoreRange,
} from "@/lib/evalScoreRange";
import {
  missingRouterModelsForScores,
  readEvalScoreCsvFile,
} from "@/lib/evalCsv";
import { errorMessage } from "@/lib/utils";
import type { AppContext } from "@/routes/AppLayout";

export default function EvalNew() {
  const ctx = useOutletContext<AppContext>();
  const navigate = useNavigate();
  const [name, setName] = useState("SWE-Bench Verified");
  const [description, setDescription] = useState("");
  const [minScore, setMinScore] = useState(DEFAULT_EVAL_MIN_SCORE);
  const [maxScore, setMaxScore] = useState(DEFAULT_EVAL_MAX_SCORE);
  const [scores, setScores] = useState<EvalScoreInput[]>([]);
  const [creating, setCreating] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [importMessage, setImportMessage] = useState<string | null>(null);
  const {
    groups: modelGroups,
    models: routerModels,
    error: modelCatalogError,
  } = useRouterModelCatalog(ctx.currentOrg.id);
  const shouldCheckMissingRouterModels = scores.length > 0;
  const modelCatalogLoading = shouldCheckMissingRouterModels && modelGroups === null;
  const missingRouterModels = shouldCheckMissingRouterModels && modelGroups !== null
    ? missingRouterModelsForScores(scores, routerModels)
    : [];
  const scoreRange = parseEvalScoreRange(minScore, maxScore);

  async function handleFileChange(event: ChangeEvent<HTMLInputElement>) {
    const input = event.currentTarget;
    const file = input.files?.[0];
    if (!file) return;
    setError(null);
    setImportMessage(null);
    try {
      const parsed = await readEvalScoreCsvFile(file);
      setScores(parsed);
      setImportMessage(`Loaded ${parsed.length} score rows from ${file.name}.`);
    } catch (e) {
      setScores([]);
      setError(errorMessage(e));
    } finally {
      input.value = "";
    }
  }

  async function handleSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!name.trim() || !scoreRange) return;
    setCreating(true);
    setError(null);
    try {
      const created = await createEval(ctx.currentOrg.id, {
        name: name.trim(),
        description: description.trim() || null,
        min_score: scoreRange.min_score,
        max_score: scoreRange.max_score,
        scores,
      });
      navigate(`/evals/${created.id}`);
    } catch (e) {
      setError(errorMessage(e));
      setCreating(false);
    }
  }

  return (
    <div className="px-6 py-6">
      <Link
        to="/evals"
        className="mb-4 inline-flex items-center gap-1.5 text-sm text-muted-foreground hover:text-foreground"
      >
        <ArrowLeft className="h-4 w-4" />
        Evals
      </Link>

      <form id="eval-form" onSubmit={handleSubmit} className="contents" />

      <div className="sticky top-0 z-20 -mx-6 mb-6 flex items-start justify-between gap-4 border-b border-border bg-background/95 px-6 py-3 backdrop-blur supports-[backdrop-filter]:bg-background/80">
        <div className="min-w-0">
          <h1 className="text-xl font-medium">Create Eval</h1>
          <p className="mt-1 text-sm text-muted-foreground">
            Upload model scores for benchmarks like SWE-bench.
          </p>
        </div>
        <Button
          type="submit"
          form="eval-form"
          size="sm"
          disabled={creating || !name.trim() || !scoreRange}
          className="shrink-0"
        >
          {creating ? (
            "Creating…"
          ) : (
            <>
              <Plus className="mr-1 h-4 w-4" />
              Create
            </>
          )}
        </Button>
      </div>

      <div className="space-y-6">
        <section>
          <EvalSectionHeader title="Scorecard" />
          <div className="space-y-4">
            <Field label="Name">
              <Input
                form="eval-form"
                value={name}
                onChange={(event) => setName(event.target.value)}
                disabled={creating}
                placeholder="SWE-Bench Verified"
              />
            </Field>
            <div className="grid gap-4 md:grid-cols-2">
              <Field label={<EvalScoreRangeLabel>Minimum Score</EvalScoreRangeLabel>}>
                <Input
                  form="eval-form"
                  type="number"
                  value={minScore}
                  onChange={(event) => setMinScore(event.target.value)}
                  disabled={creating}
                  placeholder="0"
                />
              </Field>
              <Field label={<EvalScoreRangeLabel>Maximum Score</EvalScoreRangeLabel>}>
                <Input
                  form="eval-form"
                  type="number"
                  value={maxScore}
                  onChange={(event) => setMaxScore(event.target.value)}
                  disabled={creating}
                  placeholder="100"
                />
              </Field>
            </div>
            <Field label="Description">
              <textarea
                form="eval-form"
                value={description}
                onChange={(event) => setDescription(event.target.value)}
                disabled={creating}
                rows={3}
                placeholder="What this benchmark measures and how the score was produced."
                className="min-h-20 w-full resize-y border border-input bg-background px-3 py-2 text-sm outline-none ring-offset-background placeholder:text-muted-foreground focus-visible:ring-1 focus-visible:ring-ring disabled:cursor-not-allowed disabled:opacity-50"
              />
            </Field>
          </div>
        </section>

        <Separator />

        <section>
          <EvalSectionHeader
            title="Scores CSV"
            compact
            help={
              <>
                Header must start with <code>model_id,score</code>. Optional
                columns: <code>thinking_level</code> and <code>notes</code>.
              </>
            }
          />
          <div className="flex flex-wrap items-center gap-3">
            <input
              id="eval-csv-upload"
              type="file"
              accept=".csv,text/csv"
              onChange={handleFileChange}
              disabled={creating}
              className="sr-only"
            />
            <label
              htmlFor="eval-csv-upload"
              aria-disabled={creating}
              className={`inline-flex h-9 items-center border border-input bg-background px-3 text-sm text-foreground ${
                creating
                  ? "cursor-not-allowed opacity-50"
                  : "cursor-pointer hover:bg-accent hover:text-accent-foreground"
              }`}
            >
              <Upload className="mr-2 h-4 w-4" />
              Upload CSV
            </label>
          </div>
          {importMessage && (
            <div className="mt-3 border border-brand/40 bg-brand/10 p-3 text-sm">
              {importMessage}
            </div>
          )}
          {modelCatalogLoading && !modelCatalogError ? (
            <div className="mt-3 border border-border bg-muted/20 p-3 text-sm text-muted-foreground">
              Checking Router Model Coverage…
            </div>
          ) : null}
          {shouldCheckMissingRouterModels && modelCatalogError ? (
            <div className="mt-3 border border-border bg-muted/20 p-3 text-sm text-muted-foreground">
              Missing Router Model Warnings Unavailable: {modelCatalogError}
            </div>
          ) : null}
          <EvalCsvMissingRouterModelsWarning
            missingModels={missingRouterModels}
            className="mt-3"
          />
          <ScorePreview scores={scores} />
        </section>

        {error && (
          <div className="border border-destructive/50 bg-destructive/10 p-3 text-sm">
            {error}
          </div>
        )}
      </div>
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

function ScorePreview({ scores }: { scores: EvalScoreInput[] }) {
  if (scores.length === 0) {
    return (
      <p className="mt-3 text-sm text-muted-foreground">
        No scores loaded yet. You can create an empty eval and add scores later.
      </p>
    );
  }
  return (
    <div className="mt-4 overflow-hidden border border-border">
      <table className="w-full text-left text-sm">
        <thead className="bg-muted/40 text-xs uppercase tracking-widest text-muted-foreground">
          <tr>
            <th className="px-3 py-2 font-medium">Model</th>
            <th className="px-3 py-2 font-medium">Score</th>
            <th className="px-3 py-2 font-medium">Thinking</th>
            <th className="px-3 py-2 font-medium">Notes</th>
          </tr>
        </thead>
        <tbody>
          {scores.slice(0, 5).map((score, index) => (
            <tr key={`${score.model_id}-${index}`} className="border-t border-border">
              <td className="px-3 py-2 font-mono text-xs">{score.model_id}</td>
              <td className="px-3 py-2">{score.score}</td>
              <td className="px-3 py-2 text-muted-foreground">
                {score.thinking_level ?? "Any"}
              </td>
              <td className="px-3 py-2 text-muted-foreground">{score.notes || "—"}</td>
            </tr>
          ))}
        </tbody>
      </table>
      {scores.length > 5 && (
        <div className="border-t border-border px-3 py-2 text-xs text-muted-foreground">
          Showing 5 of {scores.length} rows.
        </div>
      )}
    </div>
  );
}

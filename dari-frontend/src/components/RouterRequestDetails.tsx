import { useState, type ReactNode } from "react";

import { Button } from "@/components/ui/button";
import { apiFetchBlob } from "@/lib/api";
import type { RouterRequest, RouterRequestUsage } from "@/lib/auth";
import { formatDateTime as formatDateTimeBase, formatDuration } from "@/lib/format";
import { resolvedKeySourceLabel } from "@/lib/providerKeySource";

export function RouterRequestDetails({ request }: { request: RouterRequest }) {
  return (
    <div className="space-y-5 text-sm">
      {request.error_code || request.error_message ? (
        <div className="rounded border border-destructive/30 bg-destructive/10 p-3 text-destructive">
          <div className="font-medium">Request Failed</div>
          <div className="mt-1 text-xs">
            {request.error_code ? `${request.error_code}: ` : null}
            {request.error_message ?? "No error message was recorded."}
          </div>
        </div>
      ) : null}

      <Section title="Request Metadata">
        <dl className="grid gap-2 text-xs sm:grid-cols-3">
          <MetadataItem label="Messages" value={String(request.message_count)} />
          <MetadataItem label="Tools" value={request.has_tools ? "Present" : "None"} />
          <MetadataItem label="Stream" value={request.stream ? "Yes" : "No"} />
          <MetadataItem label="ZDR" value={request.zdr ? "On" : "Off"} />
          <MetadataItem label="Created" value={formatDateTime(request.created_at)} />
        </dl>
      </Section>

      <Section title="Routing Decision">
        <dl className="grid gap-2 text-xs sm:grid-cols-2 lg:grid-cols-4">
          <MetadataItem
            label="Strategy"
            value={
              request.routing_strategy === "custom"
                ? "Describe Your Router"
                : "Finetuned SLM Router"
            }
          />
          <MetadataItem
            label="Selected Model"
            value={formatModelTarget(request.selected_model, request.selected_reasoning_effort)}
            mono
          />
          <MetadataItem
            label="Provider Key"
            value={
              request.provider_key_source
                ? resolvedKeySourceLabel(request.provider_key_source)
                : "—"
            }
          />
          <MetadataItem label="Warm Tokens" value={nullableNumber(request.prefix_warm_tokens)} />
        </dl>
        <SelectorDetails request={request} />
      </Section>

      <Section title="Timing">
        <dl className="grid gap-2 text-xs sm:grid-cols-3">
          <MetadataItem label="Total" value={formatDuration(request.total_latency_ms)} />
          <MetadataItem label="Selector" value={formatDuration(request.selector_latency_ms)} />
          <MetadataItem label="Provider" value={formatDuration(request.provider_latency_ms)} />
          <MetadataItem label="Received" value={formatDateTime(request.received_at)} />
          <MetadataItem
            label="Completed"
            value={request.completed_at ? formatDateTime(request.completed_at) : "—"}
          />
        </dl>
      </Section>

      {request.provider?.usage ? (
        <Section title="Provider Usage">
          <UsageDetails usage={request.provider.usage} />
        </Section>
      ) : null}

      {request.client_request_url ? (
        <Section title="Raw Request">
          <RawRequestViewer url={request.client_request_url} />
        </Section>
      ) : null}
    </div>
  );
}

function RawRequestViewer({ url }: { url: string }) {
  const [open, setOpen] = useState(false);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [content, setContent] = useState<string | null>(null);

  const toggle = async () => {
    if (open) {
      setOpen(false);
      return;
    }
    setOpen(true);
    if (content !== null || loading) return;
    setLoading(true);
    setError(null);
    try {
      const blob = await apiFetchBlob(url);
      setContent(prettyPrint(await blob.text()));
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to load the raw request.");
    } finally {
      setLoading(false);
    }
  };

  return (
    <div>
      <Button type="button" variant="outline" size="sm" onClick={() => void toggle()}>
        {open ? "Hide Request Body" : "Show Request Body"}
      </Button>
      {open ? (
        error ? (
          <p className="mt-2 text-xs text-destructive">{error}</p>
        ) : (
          <pre className="mt-2 max-h-96 overflow-auto rounded border border-border bg-muted/20 p-3 text-xs">
            {loading ? "Loading…" : content}
          </pre>
        )
      ) : null}
    </div>
  );
}

function prettyPrint(text: string): string {
  try {
    return JSON.stringify(JSON.parse(text), null, 2);
  } catch {
    return text;
  }
}

function SelectorDetails({ request }: { request: RouterRequest }) {
  const selector = request.selector;
  const candidateModels = modelTargets(selector?.candidate_models);
  const evals = recordArray(selector?.evals);
  const pruning = pruningDetails(request.decision_details);

  if (selector === null) {
    return (
      <p className="mt-3 rounded border border-border bg-muted/20 p-3 text-sm text-muted-foreground">
        No selector details were recorded for this request.
      </p>
    );
  }

  return (
    <div className="mt-3 space-y-3">
      <dl className="grid gap-2 text-xs sm:grid-cols-2">
        <MetadataItem
          label="Candidate Models"
          value={
            candidateModels.length > 0 ? (
              <span className="flex flex-wrap gap-1.5">
                {candidateModels.map(({ model, thinkingLevel }) => (
                  <span
                    key={`${model}:${thinkingLevel ?? "unknown"}`}
                    className="border border-border bg-muted/40 px-1.5 py-0.5 font-mono text-xs"
                  >
                    {formatModelTarget(model, thinkingLevel)}
                  </span>
                ))}
              </span>
            ) : (
              "—"
            )
          }
        />
        <MetadataItem label="Pruned Models" value={<PrunedModelsValue pruning={pruning} />} />
      </dl>

      <dl className="grid gap-2 text-xs sm:grid-cols-3">
        <MetadataItem label="Imported Evals" value={evals.length ? String(evals.length) : "—"} />
        <MetadataItem label="Previous Model" value={selector?.previous_model ?? "—"} mono />
        <MetadataItem label="Provider Stop" value={request.provider?.stop_reason ?? "—"} />
      </dl>

      {selector?.reason ? (
        <DetailBox label="Selector Reason">
          <p className="text-sm text-foreground">{selector.reason}</p>
        </DetailBox>
      ) : null}
    </div>
  );
}

type PrunedModel = {
  model: string;
  thinkingLevel: string;
};

type PruningDetails = {
  models: PrunedModel[];
};

function PrunedModelsValue({ pruning }: { pruning: PruningDetails | null }) {
  if (!pruning || pruning.models.length === 0) return "None";

  return (
    <span className="flex flex-wrap gap-1.5">
      {pruning.models.map(({ model, thinkingLevel }) => (
        <span
          key={`${model}:${thinkingLevel}`}
          className="border border-border bg-muted/40 px-1.5 py-0.5 font-mono text-xs"
        >
          {model} / {thinkingLevel}
        </span>
      ))}
    </span>
  );
}

function UsageDetails({ usage }: { usage: RouterRequestUsage }) {
  return (
    <dl className="grid gap-2 text-xs sm:grid-cols-4">
      <MetadataItem label="Input Tokens" value={nullableNumber(usage.input_tokens)} />
      <MetadataItem label="Cache Read" value={nullableNumber(usage.cache_read_tokens)} />
      <MetadataItem label="Cache Write" value={nullableNumber(usage.cache_write_tokens)} />
      <MetadataItem label="Output Tokens" value={nullableNumber(usage.output_tokens)} />
      <MetadataItem label="Total Tokens" value={nullableNumber(usage.total_tokens)} />
      <MetadataItem label="Input Cost" value={formatCost(usage.input_cost_usd)} />
      <MetadataItem label="Cache Read Cost" value={formatCost(usage.cache_read_cost_usd)} />
      <MetadataItem label="Cache Write Cost" value={formatCost(usage.cache_write_cost_usd)} />
      <MetadataItem label="Output Cost" value={formatCost(usage.output_cost_usd)} />
      <MetadataItem label="Total Cost" value={formatCost(usage.total_cost_usd)} />
    </dl>
  );
}

function Section({ title, children }: { title: string; children: ReactNode }) {
  return (
    <section>
      <h4 className="mb-2 text-xs font-medium uppercase tracking-wide text-muted-foreground">
        {title}
      </h4>
      {children}
    </section>
  );
}

function DetailBox({ label, children }: { label: string; children: ReactNode }) {
  return (
    <div className="rounded border border-border bg-muted/20 p-2 text-xs">
      <div className="text-muted-foreground">{label}</div>
      <div className="mt-1.5">{children}</div>
    </div>
  );
}

function MetadataItem({
  label,
  value,
  mono = false,
}: {
  label: string;
  value: ReactNode;
  mono?: boolean;
}) {
  return (
    <div className="rounded border border-border bg-muted/20 p-2">
      <dt className="text-muted-foreground">{label}</dt>
      <dd className={`mt-0.5 break-words font-medium text-foreground ${mono ? "font-mono" : ""}`}>
        {value}
      </dd>
    </div>
  );
}

function formatDateTime(value: string): string {
  return formatDateTimeBase(value, { seconds: true });
}

function nullableNumber(value: number | null): string {
  return value === null ? "—" : String(value);
}

function formatCost(value: string | null): string {
  if (!value) return "—";
  const numeric = Number(value);
  if (!Number.isFinite(numeric)) return `$${value}`;
  return `$${numeric.toFixed(6)}`;
}

type ModelTarget = {
  model: string;
  thinkingLevel: string | null;
};

function modelTargets(value: unknown): ModelTarget[] {
  if (!Array.isArray(value)) return [];
  return value.flatMap((item) => {
    if (typeof item === "string") return [{ model: item, thinkingLevel: null }];
    const candidate = record(item);
    const model = candidate?.model;
    const thinkingLevel = candidate?.thinking_level;
    return typeof model === "string"
      ? [{ model, thinkingLevel: typeof thinkingLevel === "string" ? thinkingLevel : null }]
      : [];
  });
}

function formatModelTarget(model: string | null, thinkingLevel: string | null): string {
  if (!model) return "—";
  return thinkingLevel ? `${model} / ${thinkingLevel}` : model;
}

function recordArray(value: unknown): Record<string, unknown>[] {
  return Array.isArray(value)
    ? value.filter(
        (item): item is Record<string, unknown> =>
          typeof item === "object" && item !== null && !Array.isArray(item)
      )
    : [];
}

function record(value: unknown): Record<string, unknown> | null {
  return typeof value === "object" && value !== null && !Array.isArray(value)
    ? (value as Record<string, unknown>)
    : null;
}

function pruningDetails(decisionDetails: Record<string, unknown>): PruningDetails | null {
  const customRules = record(decisionDetails.custom_rules);
  const audit = record(decisionDetails.candidate_pruning) ?? record(customRules?.pruning);
  if (!audit) return null;

  const models = recordArray(audit.pruned_candidates).flatMap((candidate) => {
    const model = candidate.model;
    const thinkingLevel = candidate.reasoning_effort;
    return typeof model === "string" && typeof thinkingLevel === "string"
      ? [{ model, thinkingLevel }]
      : [];
  });

  return { models };
}

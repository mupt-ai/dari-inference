import {
  Sheet,
  SheetContent,
  SheetDescription,
  SheetHeader,
  SheetTitle,
} from "@/components/ui/sheet";
import { formatDateTime } from "@/lib/dates";
import {
  displayModel,
  formatJson,
  formatTokenCount,
  generationRowModel,
} from "@/lib/generation-display";
import type {
  RoutingGeneration,
  RoutingProviderCall,
  RoutingSelection,
} from "@/lib/generations";
import { formatProviderName } from "@/lib/model-catalog";

export function GenerationDetailsSheet({
  generation,
  onOpenChange,
}: {
  generation: RoutingGeneration | null;
  onOpenChange: (open: boolean) => void;
}) {
  return (
    <Sheet open={generation !== null} onOpenChange={onOpenChange}>
      <SheetContent className="w-full overflow-y-auto sm:max-w-xl">
        {generation ? <GenerationDetails generation={generation} /> : null}
      </SheetContent>
    </Sheet>
  );
}

function GenerationDetails({ generation }: { generation: RoutingGeneration }) {
  const row = generationRowModel(generation);
  return (
    <div className="space-y-6">
      <SheetHeader>
        <SheetTitle>Generation Details</SheetTitle>
        <SheetDescription>{generation.id}</SheetDescription>
      </SheetHeader>

      {generation.error_message ? (
        <section className="border border-destructive/40 bg-destructive/10 p-3 text-sm">
          <div className="mb-1 font-medium text-foreground">
            {generation.error_code ?? "error"}
          </div>
          <div className="text-destructive-foreground">
            {generation.error_message}
          </div>
        </section>
      ) : null}

      <section className="space-y-3">
        <SectionTitle>Summary</SectionTitle>
        <DetailGrid
          rows={[
            ["Date", formatDateTime(generation.created_at)],
            ["Status", generation.status],
            ["Usage Type", row.usageType],
            ["Requested Model", generation.requested_model],
            ["Selected Model", generation.selected_model ?? "-"],
            [
              "Display Model",
              displayModel(generation.selected_model ?? generation.requested_model),
            ],
            ["Provider", row.provider],
            ["Input", row.input],
            ["Output", row.output],
            ["Total", formatTokenCount(generation.total_tokens)],
          ]}
        />
      </section>

      <section className="space-y-3">
        <SectionTitle>Identifiers</SectionTitle>
        <DetailGrid
          rows={[
            ["Generation ID", generation.id],
            ["Request ID", generation.request_id],
          ]}
        />
      </section>

      <section className="space-y-3">
        <SectionTitle>Provider Calls</SectionTitle>
        {generation.provider_calls.length === 0 ? (
          <div className="border border-border bg-muted/30 p-3 text-sm text-muted-foreground">
            {generation.status === "failed"
              ? "Rejected before provider execution."
              : "No provider call recorded."}
          </div>
        ) : (
          <div className="space-y-3">
            {generation.provider_calls.map((call) => (
              <ProviderCallDetails key={call.id} call={call} />
            ))}
          </div>
        )}
      </section>

      {generation.routing_selection ? (
        <RoutingDecisionDetails routingSelection={generation.routing_selection} />
      ) : null}

      <section className="space-y-3">
        <SectionTitle>Request Metadata</SectionTitle>
        <JsonBlock value={formatJson(generation.request_metadata)} />
      </section>

      <section className="space-y-3">
        <SectionTitle>Routing</SectionTitle>
        <JsonBlock value={formatJson(generation.routing)} />
      </section>

      <section className="space-y-3">
        <SectionTitle>Stream Options</SectionTitle>
        <JsonBlock value={formatJson(generation.stream_options)} />
      </section>
    </div>
  );
}

function RoutingDecisionDetails({
  routingSelection,
}: {
  routingSelection: RoutingSelection;
}) {
  return (
    <section className="space-y-3">
      <SectionTitle>Routing Decision</SectionTitle>
      <DetailGrid
        rows={[
          ["Virtual Model", routingSelection.virtual_model],
          ["Selector Model", routingSelection.selector_model],
          ["Selected Model", routingSelection.selected_model],
        ]}
      />
      <CandidateList
        title="Ranked Models"
        models={routingSelection.ranked_models}
        selectedModel={routingSelection.selected_model}
        ordered
      />
      <CandidateList
        title="Effective Candidates"
        models={routingSelection.effective_candidates}
        selectedModel={routingSelection.selected_model}
      />
      <CandidateList
        title="Requested Candidates"
        models={routingSelection.requested_candidates}
        selectedModel={routingSelection.selected_model}
      />
    </section>
  );
}

function CandidateList({
  title,
  models,
  selectedModel,
  ordered = false,
}: {
  title: string;
  models: string[];
  selectedModel: string;
  ordered?: boolean;
}) {
  return (
    <div className="space-y-2">
      <div className="flex items-center justify-between gap-3 text-xs">
        <span className="font-medium text-muted-foreground">{title}</span>
        <span className="text-muted-foreground">{models.length}</span>
      </div>
      {models.length === 0 ? (
        <div className="border border-border bg-muted/30 p-3 text-xs text-muted-foreground">
          -
        </div>
      ) : (
        <div className="max-h-48 overflow-auto border border-border bg-muted/20">
          {models.map((model, index) => (
            <div
              key={`${title}-${model}-${index}`}
              className="flex items-center gap-2 border-b border-border px-3 py-2 last:border-b-0"
            >
              {ordered ? (
                <span className="w-6 shrink-0 text-right font-mono text-xs text-muted-foreground">
                  {index + 1}
                </span>
              ) : null}
              <span className="min-w-0 flex-1 break-all font-mono text-xs text-foreground">
                {model}
              </span>
              {model === selectedModel ? (
                <span className="shrink-0 border border-brand/50 px-1.5 py-0.5 text-[10px] uppercase tracking-widest text-brand">
                  selected
                </span>
              ) : null}
            </div>
          ))}
        </div>
      )}
    </div>
  );
}

function ProviderCallDetails({ call }: { call: RoutingProviderCall }) {
  return (
    <div className="border border-border p-3">
      <div className="mb-3 flex items-center justify-between gap-3">
        <div className="min-w-0 truncate text-sm font-medium">
          {formatProviderName(call.provider)} / {call.model}
        </div>
        <StatusPill status={call.status} />
      </div>
      {call.error_message ? (
        <div className="mb-3 border border-destructive/40 bg-destructive/10 p-2 text-xs text-destructive-foreground">
          {call.error_message}
        </div>
      ) : null}
      <DetailGrid
        rows={[
          ["Provider Call ID", call.id],
          ["Purpose", call.purpose],
          ["API", call.api],
          ["Public Model", call.public_model ?? "-"],
          ["Input", formatTokenCount(call.prompt_tokens)],
          ["Output", formatTokenCount(call.completion_tokens)],
          ["Total", formatTokenCount(call.total_tokens)],
          ["Upstream Generation ID", call.upstream_generation_id ?? "-"],
          ["Upstream Request ID", call.upstream_request_id ?? "-"],
          ["Upstream Response ID", call.upstream_response_id ?? "-"],
        ]}
      />
    </div>
  );
}

function DetailGrid({ rows }: { rows: Array<[string, string]> }) {
  return (
    <dl className="grid grid-cols-[140px_minmax(0,1fr)] gap-x-3 gap-y-2 text-sm">
      {rows.map(([label, value]) => (
        <div key={label} className="contents">
          <dt className="text-muted-foreground">{label}</dt>
          <dd className="min-w-0 break-words font-mono text-xs text-foreground">
            {value}
          </dd>
        </div>
      ))}
    </dl>
  );
}

function SectionTitle({ children }: { children: string }) {
  return <h2 className="text-sm font-medium text-foreground">{children}</h2>;
}

function JsonBlock({ value }: { value: string }) {
  return (
    <pre className="max-h-64 overflow-auto border border-border bg-muted/30 p-3 text-xs text-muted-foreground">
      {value}
    </pre>
  );
}

function StatusPill({ status }: { status: string }) {
  const className =
    status === "completed"
      ? "border-brand/50 text-brand"
      : status === "failed"
        ? "border-destructive/60 text-destructive-foreground"
        : "border-border text-muted-foreground";
  return (
    <span
      className={`inline-flex align-middle border px-2 py-0.5 text-[11px] uppercase tracking-widest ${className}`}
    >
      {status}
    </span>
  );
}

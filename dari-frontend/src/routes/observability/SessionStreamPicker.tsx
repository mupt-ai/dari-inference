import { useId } from "react";
import { Button } from "@/components/ui/button";
import type { AgentRequestClass, RoutingConversationStep, RoutingConversationStream } from "@/lib/routingConversations";
import { cn } from "@/lib/utils";
import { Panel } from "./activityComponents";
import { ConversationStepRow } from "./ConversationTimeline";

export const SESSION_TABS: { value: AgentRequestClass; label: string }[] = [
  { value: "main", label: "Main" },
  { value: "subagent", label: "Subagents" },
  { value: "workflow", label: "Workflows" },
  { value: "auxiliary", label: "Auxiliary" },
  { value: "compaction", label: "Compaction" },
  { value: "side_reply", label: "Side Replies" },
  { value: "unknown", label: "Unknown" },
];

export function SessionStreamPicker({ streams, requestClass, agentId, onChange }: {
  streams: RoutingConversationStream[];
  requestClass: AgentRequestClass;
  agentId?: string;
  onChange: (value: AgentRequestClass, agentId?: string) => void;
}) {
  const selectId = useId();
  const agents = streams.filter((stream) => stream.request_class === requestClass);
  const selected = agents.find((stream) => stream.agent_id === agentId);
  return (
    <section className="mt-5 space-y-3" aria-label="Session Views">
      <div className="overflow-x-auto">
        <div className="inline-flex divide-x divide-border overflow-hidden rounded-md border border-border" role="group" aria-label="Request Class">
          {SESSION_TABS.map((tab) => {
            const count = streams.filter((stream) => stream.request_class === tab.value)
              .reduce((total, stream) => total + stream.model_steps, 0);
            return <button key={tab.value} type="button" aria-pressed={requestClass === tab.value}
              className={cn("whitespace-nowrap px-3 py-2 text-xs focus-visible:outline-2 focus-visible:outline-ring",
                requestClass === tab.value ? "bg-foreground text-background" : "bg-background text-muted-foreground hover:text-foreground")}
              onClick={() => onChange(tab.value,
                tab.value === "subagent" || tab.value === "workflow"
                  ? streams.find((stream) => stream.request_class === tab.value)?.agent_id ?? undefined
                  : undefined)}>
              {tab.label} <span className="ml-1 opacity-70">{count}</span>
            </button>;
          })}
        </div>
      </div>
      {requestClass === "subagent" || requestClass === "workflow" ? (
        <div className="flex flex-wrap items-center gap-2 text-xs">
          <label htmlFor={selectId}>{requestClass === "workflow" ? "Workflow Agent" : "Subagent"}</label>
          <select id={selectId} value={agentId ?? ""}
            className="h-8 max-w-full rounded-md border border-input bg-background px-2"
            onChange={(event) => onChange(requestClass, event.target.value || undefined)}>
            {agents.length === 0 ? <option value="">No Agents</option> : null}
            {agents.map((stream) => <option key={stream.agent_id ?? "unknown"} value={stream.agent_id ?? ""}>
              {stream.agent_type ? `${stream.agent_type} · ` : ""}{stream.agent_id ?? "Missing Agent ID"} · {stream.model_steps} Steps
            </option>)}
          </select>
          {selected?.parent_agent_id ? <span className="text-muted-foreground">Parent: {selected.parent_agent_id}</span> : null}
        </div>
      ) : null}
      <p className="text-xs text-muted-foreground">
        {requestClass === "unknown"
          ? "These requests have no recognized request-class metadata. Their purpose has not been inferred from prompt text."
          : requestClass === "auxiliary" || requestClass === "compaction" || requestClass === "side_reply"
            ? "Independent background queries. These requests do not use the selector or task leases."
            : "Routing and leases are independent for each agent loop and context run."}
      </p>
    </section>
  );
}

export function ConversationQueryList({ steps, totalSteps, hasMore, loadingMore, loadMoreError, onLoadMore, focusStepId }: {
  steps: RoutingConversationStep[];
  totalSteps: number;
  hasMore: boolean;
  loadingMore: boolean;
  loadMoreError: string | null;
  onLoadMore: () => void;
  focusStepId?: string;
}) {
  return <Panel className="mt-5">
    <div className="border-b border-border px-5 py-3">
      <h2 className="text-sm font-medium">Queries</h2>
      <p className="mt-1 text-xs text-muted-foreground">{steps.length} of {totalSteps} Queries Loaded</p>
    </div>
    <ol className="divide-y divide-border">
      {[...steps].reverse().map((step, index) => <ConversationStepRow key={step.id}
        step={step} index={totalSteps - index - 1} toolExchanges={[]}
        initiallyExpanded={step.id === focusStepId} focused={step.id === focusStepId} />)}
    </ol>
    {steps.length === 0 ? <p className="px-5 py-6 text-xs text-muted-foreground">No queries in this view.</p> : null}
    {loadMoreError ? <p role="alert" className="px-5 py-2 text-xs text-destructive">{loadMoreError}</p> : null}
    {hasMore ? <div className="border-t border-border px-5 py-3"><Button variant="outline" size="sm" disabled={loadingMore} onClick={onLoadMore}>
      {loadingMore ? "Loading…" : "Load Older Queries"}
    </Button></div> : null}
  </Panel>;
}

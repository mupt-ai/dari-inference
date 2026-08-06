import { SlidersHorizontal } from "lucide-react";

import { Button } from "@/components/ui/button";
import {
  DropdownMenu,
  DropdownMenuCheckboxItem,
  DropdownMenuContent,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu";
import {
  ROUTING_ACTIVITY_SOURCE_PROTOCOLS,
  activitySourceProtocols,
  type RoutingActivitySourceProtocol,
} from "@/lib/routingActivitySources";
import { cn } from "@/lib/utils";

const PROTOCOL_LABELS: Record<RoutingActivitySourceProtocol, string> = {
  openai_chat: "Chat Completions",
  openai_responses: "OpenAI Responses",
  anthropic_messages: "Anthropic Messages",
};

export function SourceProtocolFilter({
  value,
  onChange,
}: {
  value: RoutingActivitySourceProtocol[];
  onChange: (value: RoutingActivitySourceProtocol[]) => void;
}) {
  const selected = activitySourceProtocols(value);
  const allSelected =
    selected.length === ROUTING_ACTIVITY_SOURCE_PROTOCOLS.length;
  const triggerLabel = allSelected
    ? "All Protocols"
    : selected.length === 1
      ? PROTOCOL_LABELS[selected[0]]
      : `${selected.length} Protocols`;

  const toggleProtocol = (protocol: RoutingActivitySourceProtocol) => {
    const next = selected.includes(protocol)
      ? selected.filter((candidate) => candidate !== protocol)
      : [...selected, protocol];
    if (!next.length) return;
    onChange(activitySourceProtocols(next));
  };

  return (
    <DropdownMenu>
      <DropdownMenuTrigger asChild>
        <Button
          type="button"
          variant="outline"
          aria-label="Filter by source protocol"
          className={cn(
            "h-8 w-44 justify-between gap-3 px-2 text-xs",
            !allSelected && "text-brand",
          )}
        >
          <span className="min-w-0 truncate text-left">{triggerLabel}</span>
          <SlidersHorizontal
            className="size-3.5 shrink-0 opacity-60"
            aria-hidden="true"
          />
        </Button>
      </DropdownMenuTrigger>
      <DropdownMenuContent align="start" className="w-52">
        <DropdownMenuCheckboxItem
          checked={allSelected}
          onCheckedChange={() =>
            onChange([...ROUTING_ACTIVITY_SOURCE_PROTOCOLS])
          }
        >
          All Protocols
        </DropdownMenuCheckboxItem>
        {ROUTING_ACTIVITY_SOURCE_PROTOCOLS.map((protocol) => (
          <DropdownMenuCheckboxItem
            key={protocol}
            checked={selected.includes(protocol)}
            onSelect={(event) => event.preventDefault()}
            onCheckedChange={() => toggleProtocol(protocol)}
          >
            {PROTOCOL_LABELS[protocol]}
          </DropdownMenuCheckboxItem>
        ))}
      </DropdownMenuContent>
    </DropdownMenu>
  );
}

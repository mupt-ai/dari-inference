import { SlidersHorizontal } from "lucide-react";

import { Button } from "@/components/ui/button";
import {
  DropdownMenu,
  DropdownMenuCheckboxItem,
  DropdownMenuContent,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu";
import {
  ROUTING_ACTIVITY_SOURCE_PROTOCOLS,
  activitySourceProtocolLabel,
  activitySourceProtocols,
  type RoutingActivitySourceProtocol,
} from "@/lib/routingActivitySources";
import { cn } from "@/lib/utils";

const DIVIDER_ADJACENT_PROTOCOL =
  ROUTING_ACTIVITY_SOURCE_PROTOCOLS[
    ROUTING_ACTIVITY_SOURCE_PROTOCOLS.length - 1
  ];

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
    : selected.length === 0
      ? "No Protocols"
      : selected.length === 1
        ? activitySourceProtocolLabel(selected[0])
        : `${selected.length} Protocols`;

  const toggleProtocol = (protocol: RoutingActivitySourceProtocol) => {
    const next = selected.includes(protocol)
      ? selected.filter((candidate) => candidate !== protocol)
      : [...selected, protocol];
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
      <DropdownMenuContent
        align="start"
        className="w-52 [&:has([data-divider-adjacent]:hover)_[role=separator]]:opacity-0"
      >
        {ROUTING_ACTIVITY_SOURCE_PROTOCOLS.map((protocol) => (
          <DropdownMenuCheckboxItem
            key={protocol}
            checked={selected.includes(protocol)}
            data-divider-adjacent={
              protocol === DIVIDER_ADJACENT_PROTOCOL ? true : undefined
            }
            indicator={<span className="block size-full bg-brand" />}
            indicatorClassName="border border-foreground p-[2px]"
            onSelect={(event) => event.preventDefault()}
            onCheckedChange={() => toggleProtocol(protocol)}
          >
            {activitySourceProtocolLabel(protocol)}
          </DropdownMenuCheckboxItem>
        ))}
        <DropdownMenuSeparator className="mx-2 my-0" />
        <DropdownMenuCheckboxItem
          checked={allSelected}
          data-divider-adjacent
          indicator={<span className="block size-full bg-brand" />}
          indicatorClassName="border border-foreground p-[2px]"
          onCheckedChange={(checked) =>
            onChange(checked ? [...ROUTING_ACTIVITY_SOURCE_PROTOCOLS] : [])
          }
        >
          All Protocols
        </DropdownMenuCheckboxItem>
      </DropdownMenuContent>
    </DropdownMenu>
  );
}

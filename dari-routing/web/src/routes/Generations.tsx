import { useEffect, useMemo, useState } from "react";
import { RefreshCw, Search } from "lucide-react";

import { GenerationDetailsSheet } from "@/components/generations/GenerationDetailsSheet";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { generationRowModel } from "@/lib/generation-display";
import { listGenerations, type RoutingGeneration } from "@/lib/generations";

export default function Generations() {
  const [generations, setGenerations] = useState<RoutingGeneration[] | null>(
    null
  );
  const [selectedGeneration, setSelectedGeneration] =
    useState<RoutingGeneration | null>(null);
  const [query, setQuery] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [refreshing, setRefreshing] = useState(false);

  const refresh = async () => {
    setRefreshing(true);
    setError(null);
    try {
      setGenerations(await listGenerations());
    } catch (caught) {
      setError(caught instanceof Error ? caught.message : String(caught));
    } finally {
      setRefreshing(false);
    }
  };

  useEffect(() => {
    let cancelled = false;
    listGenerations()
      .then((items) => {
        if (!cancelled) setGenerations(items);
      })
      .catch((caught) => {
        if (!cancelled) {
          setError(caught instanceof Error ? caught.message : String(caught));
        }
      });
    return () => {
      cancelled = true;
    };
  }, []);

  const visibleGenerations = useMemo(() => {
    const normalized = query.trim().toLowerCase();
    const source = generations ?? [];
    if (!normalized) return source;
    return source.filter((generation) =>
      [
        generation.id,
        generation.request_id,
        generation.requested_model,
        generation.selected_model ?? "",
        generation.status,
        generation.error_code ?? "",
        generation.user ?? "",
      ]
        .join(" ")
        .toLowerCase()
        .includes(normalized)
    );
  }, [generations, query]);

  return (
    <div className="px-6 py-6">
      <div className="mb-6 flex flex-col gap-4 lg:flex-row lg:items-start lg:justify-between">
        <div>
          <h1 className="text-xl font-medium">Executions</h1>
          <p className="mt-1 text-sm text-muted-foreground">
            Recent routing generations and upstream provider calls.
          </p>
        </div>
        <div className="flex w-full flex-col gap-2 sm:flex-row lg:w-auto">
          <div className="relative sm:w-80">
            <Search className="pointer-events-none absolute left-3 top-1/2 h-4 w-4 -translate-y-1/2 text-muted-foreground" />
            <Input
              value={query}
              onChange={(event) => setQuery(event.target.value)}
              placeholder="Search executions"
              className="pl-9"
            />
          </div>
          <Button
            type="button"
            variant="outline"
            onClick={refresh}
            disabled={refreshing}
          >
            <RefreshCw className="mr-1.5 h-4 w-4" />
            {refreshing ? "Refreshing..." : "Refresh"}
          </Button>
        </div>
      </div>

      {error ? (
        <div className="mb-6 border border-destructive/50 bg-destructive/10 p-3 text-sm">
          {error}
        </div>
      ) : null}

      {generations === null && !error ? (
        <div className="text-sm text-muted-foreground">loading...</div>
      ) : visibleGenerations.length === 0 ? (
        <div className="border border-border bg-card p-6 text-sm text-muted-foreground">
          No executions found.
        </div>
      ) : (
        <div className="overflow-x-auto border border-border">
          <table className="w-full min-w-[980px] border-collapse text-left text-sm">
            <thead className="sticky top-0 z-10 border-b border-border bg-muted text-xs text-muted-foreground">
              <tr>
                <TableHead>Date</TableHead>
                <TableHead>Model</TableHead>
                <TableHead>Provider</TableHead>
                <TableHead>Input</TableHead>
                <TableHead>Output</TableHead>
                <TableHead>Status</TableHead>
                <TableHead>Usage Type</TableHead>
              </tr>
            </thead>
            <tbody>
              {visibleGenerations.map((generation) => (
                <GenerationTableRow
                  key={generation.id}
                  generation={generation}
                  onSelect={setSelectedGeneration}
                />
              ))}
            </tbody>
          </table>
        </div>
      )}

      <GenerationDetailsSheet
        generation={selectedGeneration}
        onOpenChange={(open) => {
          if (!open) setSelectedGeneration(null);
        }}
      />
    </div>
  );
}

function TableHead({ children }: { children: string }) {
  return (
    <th className="whitespace-nowrap px-4 py-2 font-medium transition-colors hover:bg-muted">
      {children}
    </th>
  );
}

function GenerationTableRow({
  generation,
  onSelect,
}: {
  generation: RoutingGeneration;
  onSelect: (generation: RoutingGeneration) => void;
}) {
  const row = generationRowModel(generation);
  return (
    <tr
      className="group cursor-pointer border-b border-border hover:bg-muted/50"
      onClick={() => onSelect(generation)}
      tabIndex={0}
      onKeyDown={(event) => {
        if (event.key === "Enter" || event.key === " ") {
          event.preventDefault();
          onSelect(generation);
        }
      }}
    >
      <TableCell>{formatCompactDateTime(generation.created_at)}</TableCell>
      <TableCell>{row.model}</TableCell>
      <TableCell>{row.provider}</TableCell>
      <TableCell>
        <TokenValue value={row.input} />
      </TableCell>
      <TableCell>
        <TokenValue value={row.output} />
      </TableCell>
      <TableCell>
        <StatusPill status={generation.status} />
      </TableCell>
      <TableCell>{row.usageType}</TableCell>
    </tr>
  );
}

function TableCell({ children }: { children: React.ReactNode }) {
  return (
    <td className="px-4 py-3 align-middle text-sm">
      <div className="flex min-h-6 max-w-[260px] items-center truncate whitespace-nowrap leading-6">
        {children}
      </div>
    </td>
  );
}

function TokenValue({ value }: { value: string }) {
  return (
    <span className="inline-flex items-center gap-1 align-middle">
      <span>{value}</span>
      {value === "-" ? null : <span className="text-xs text-muted-foreground">tok</span>}
    </span>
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

function formatCompactDateTime(iso: string): string {
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return iso;
  return date.toLocaleString(undefined, {
    month: "short",
    day: "numeric",
    hour: "numeric",
    minute: "2-digit",
  });
}

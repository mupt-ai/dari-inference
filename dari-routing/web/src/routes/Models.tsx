import { useEffect, useMemo, useState } from "react";
import { ChevronDown, Search } from "lucide-react";

import { Button } from "@/components/ui/button";
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu";
import { Input } from "@/components/ui/input";
import {
  filterAndSortModels,
  formatCompactContext,
  formatInteger,
  formatModelPrice,
  formatProviderName,
  MODEL_SORT_OPTIONS,
  type ModelSortKey,
} from "@/lib/model-catalog";
import { listModels, type ModelInfo } from "@/lib/models";

export default function Models() {
  const [models, setModels] = useState<ModelInfo[] | null>(null);
  const [query, setQuery] = useState("");
  const [provider, setProvider] = useState("all");
  const [sortKey, setSortKey] = useState<ModelSortKey>("context_desc");
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let cancelled = false;
    listModels()
      .then((items) => {
        if (!cancelled) setModels(items);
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

  const providers = useMemo(() => {
    const unique = new Set((models ?? []).map((model) => model.provider));
    return ["all", ...Array.from(unique).sort()];
  }, [models]);

  const visibleModels = useMemo(() => {
    return filterAndSortModels(models ?? [], { provider, query, sortKey });
  }, [models, provider, query, sortKey]);

  const activeSort = MODEL_SORT_OPTIONS.find(
    (option) => option.value === sortKey
  );
  const activeProvider =
    provider === "all" ? "All providers" : formatProviderName(provider);

  return (
    <div className="px-6 py-6">
      <div className="mb-6">
        <div className="flex flex-col gap-4 lg:flex-row lg:items-center lg:justify-between">
          <h1 className="text-xl font-medium">Models</h1>
          <div className="flex w-full flex-col gap-2 sm:flex-row lg:w-auto lg:shrink-0">
            <div className="relative sm:w-80">
              <Search className="pointer-events-none absolute left-3 top-1/2 h-4 w-4 -translate-y-1/2 text-muted-foreground" />
              <Input
                value={query}
                onChange={(event) => setQuery(event.target.value)}
                placeholder="Search models"
                className="pl-9"
              />
            </div>
            <DropdownMenu>
              <DropdownMenuTrigger asChild>
                <Button
                  type="button"
                  variant="outline"
                  className="h-10 min-w-40 justify-between gap-3 px-3"
                >
                  <span className="truncate">{activeProvider}</span>
                  <ChevronDown className="h-4 w-4 shrink-0 text-muted-foreground" />
                </Button>
              </DropdownMenuTrigger>
              <DropdownMenuContent align="end" className="w-40">
                {providers.map((item) => (
                  <DropdownMenuItem
                    key={item}
                    onSelect={() => setProvider(item)}
                    className="w-full whitespace-nowrap bg-background px-3 py-2 text-left text-sm text-foreground focus:bg-accent focus:text-accent-foreground"
                  >
                    {item === "all" ? "All providers" : formatProviderName(item)}
                  </DropdownMenuItem>
                ))}
              </DropdownMenuContent>
            </DropdownMenu>
            <DropdownMenu>
              <DropdownMenuTrigger asChild>
                <Button
                  type="button"
                  variant="outline"
                  className="h-10 min-w-56 justify-between gap-3 px-3"
                >
                  <span className="truncate">
                    {activeSort?.label ?? "Context: High to Low"}
                  </span>
                  <ChevronDown className="h-4 w-4 shrink-0 text-muted-foreground" />
                </Button>
              </DropdownMenuTrigger>
              <DropdownMenuContent align="end" className="w-56">
                {MODEL_SORT_OPTIONS.map((option) => (
                  <DropdownMenuItem
                    key={option.value}
                    onSelect={() => setSortKey(option.value)}
                    className="w-full whitespace-nowrap bg-background px-3 py-2 text-left text-sm text-foreground focus:bg-accent focus:text-accent-foreground"
                  >
                    {option.label}
                  </DropdownMenuItem>
                ))}
              </DropdownMenuContent>
            </DropdownMenu>
          </div>
        </div>
      </div>

      {error ? (
        <div className="mb-6 border border-destructive/50 bg-destructive/10 p-3 text-sm">
          {error}
        </div>
      ) : null}

      {models === null && !error ? (
        <div className="text-sm text-muted-foreground">loading...</div>
      ) : (
        <div className="divide-y divide-border border-y border-border">
          {visibleModels.map((model) => (
            <ModelRow key={model.id} model={model} />
          ))}
        </div>
      )}
    </div>
  );
}

function ModelRow({ model }: { model: ModelInfo }) {
  return (
    <div className="grid min-h-16 grid-cols-[minmax(0,1fr)_auto] items-center gap-4 bg-background py-3">
      <div className="min-w-0">
        <div className="flex min-w-0 items-center gap-2">
          <div className="truncate font-mono text-sm text-foreground">
            {model.id}
          </div>
          <div className="hidden shrink-0 rounded-sm border border-border px-1.5 py-0.5 text-[10px] uppercase tracking-widest text-muted-foreground md:block">
            {formatProviderName(model.provider)}
          </div>
          {model.reasoning ? (
            <div className="hidden shrink-0 rounded-sm border border-border px-1.5 py-0.5 text-[10px] uppercase tracking-widest text-muted-foreground lg:block">
              reasoning
            </div>
          ) : null}
        </div>
        <div className="relative mt-1 flex items-center gap-2 truncate text-xs text-muted-foreground/80">
          <span className="truncate">{model.name}</span>
          <span className="h-3 border-l" />
          <span>
            by{" "}
            <span className="text-inherit underline hover:text-muted-foreground">
              {model.owned_by}
            </span>
          </span>
          <span className="h-3 border-l hidden md:inline" />
          <span className="hidden md:inline">
            {formatCompactContext(model.context_window)} context
          </span>
          <span className="h-3 border-l" />
          <span>
            {formatModelPrice(model.pricing.input)} input{" "}
            <span className="hidden md:inline">tokens</span>
          </span>
          <span className="h-3 border-l" />
          <span>
            {formatModelPrice(model.pricing.output)} output{" "}
            <span className="hidden md:inline">tokens</span>
          </span>
          <div className="pointer-events-none absolute bottom-0 right-0 h-8 w-3 bg-gradient-to-r from-transparent to-background md:hidden" />
        </div>
      </div>
      <div className="hidden min-w-0 text-right text-xs text-muted-foreground xl:block">
        <div className="truncate">{model.api}</div>
        <div className="mt-1 truncate">
          {model.input.includes("image") ? "text, image" : "text"} · max{" "}
          {formatInteger(model.max_tokens)}
        </div>
      </div>
    </div>
  );
}

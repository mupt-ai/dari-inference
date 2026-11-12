import { useId, useMemo, useState } from "react";
import * as DialogPrimitive from "@radix-ui/react-dialog";
import {
  ChevronDown,
  KeyRound,
  Search,
  UserRound,
  UsersRound,
  X,
} from "lucide-react";

import { HelpTooltip } from "@/components/EvalFormSections";
import { Button } from "@/components/ui/button";
import {
  DIALOG_CONTENT_CLASS,
  DIALOG_OVERLAY_CLASS,
} from "@/components/ui/dialog-classes";
import { Input } from "@/components/ui/input";
import { cn } from "@/lib/utils";

export type ConversationIdentityOption = {
  value: string;
  label: string;
  detail: string;
  kind: "person" | "key";
  currentUser?: boolean;
};

export function ConversationIdentitySelect({
  value,
  options,
  onChange,
}: {
  value: string | null;
  options: ConversationIdentityOption[];
  onChange: (value: string | null) => void;
}) {
  const [open, setOpen] = useState(false);
  const [query, setQuery] = useState("");
  const searchId = useId();
  const selected = options.find((option) => option.value === value) ?? null;
  const visibleOptions = useMemo(() => {
    const normalized = query.trim().toLowerCase();
    if (!normalized) return options;
    return options.filter((option) =>
      `${option.label} ${option.detail}`.toLowerCase().includes(normalized)
    );
  }, [options, query]);

  return (
    <DialogPrimitive.Root
      open={open}
      onOpenChange={(nextOpen) => {
        setOpen(nextOpen);
        if (nextOpen) setQuery("");
      }}
    >
      <DialogPrimitive.Trigger asChild>
        <Button
          type="button"
          variant="outline"
          className="min-h-12 w-full justify-between gap-4 px-3 py-2"
          aria-label="Select a person or API key"
        >
          <span className="flex min-w-0 items-center gap-2.5 text-left">
            {selected?.kind === "key" ? (
              <KeyRound className="size-4 shrink-0 text-muted-foreground" />
            ) : selected?.kind === "person" ? (
              <UserRound className="size-4 shrink-0 text-muted-foreground" />
            ) : (
              <UsersRound className="size-4 shrink-0 text-muted-foreground" />
            )}
            <span className="flex min-w-0 flex-col justify-center gap-1 leading-none">
              <span className="block truncate text-xs leading-none text-foreground">
                {selected?.label ?? "All People & Keys"}
              </span>
              <span className="block truncate text-[11px] leading-none text-muted-foreground">
                {selected?.detail ?? "Organization-Wide Activity"}
              </span>
            </span>
          </span>
          <ChevronDown className="size-3.5 shrink-0 text-muted-foreground" />
        </Button>
      </DialogPrimitive.Trigger>

      <DialogPrimitive.Portal>
        <DialogPrimitive.Overlay className={DIALOG_OVERLAY_CLASS} />
        <DialogPrimitive.Content
          aria-describedby={undefined}
          className={cn(
            DIALOG_CONTENT_CLASS,
            "max-h-[min(38rem,calc(100vh-2rem))] max-w-2xl overflow-hidden border border-border"
          )}
        >
          <div className="flex items-center justify-between gap-4">
            <div className="inline-flex items-center gap-1.5">
              <DialogPrimitive.Title className="text-base font-medium">
                Select Person Or API Key
              </DialogPrimitive.Title>
              <HelpTooltip label="About Select Person Or API Key">
                Review organization-wide activity or narrow it to one person or API key.
              </HelpTooltip>
            </div>
            <DialogPrimitive.Close asChild>
              <button
                type="button"
                aria-label="Close"
                className="-my-1 -mr-2 inline-flex size-8 shrink-0 items-center justify-center rounded-md text-muted-foreground hover:bg-accent hover:text-foreground focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-ring"
              >
                <X className="size-4" />
              </button>
            </DialogPrimitive.Close>
          </div>

          <label htmlFor={searchId} className="sr-only">
            Search People And API Keys
          </label>
          <div className="relative mt-5">
            <Search
              className="pointer-events-none absolute left-3 top-1/2 size-4 -translate-y-1/2 text-muted-foreground"
              aria-hidden="true"
            />
            <Input
              id={searchId}
              value={query}
              onChange={(event) => setQuery(event.target.value)}
              placeholder="Search People And API Keys…"
              className="pl-9"
              autoFocus
            />
          </div>

          <div className="mt-3 max-h-80 overflow-y-auto border-y border-border">
            {!query.trim() ? (
              <button
                type="button"
                onClick={() => {
                  onChange(null);
                  setOpen(false);
                }}
                aria-current={value === null ? "true" : undefined}
                className={cn(
                  "flex min-h-14 w-full min-w-0 items-center gap-3 border-b border-border px-3 py-2.5 text-left hover:bg-muted/20 focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-inset focus-visible:ring-ring",
                  value === null && "bg-muted/30"
                )}
              >
                <span className="flex size-8 shrink-0 items-center justify-center rounded-md border border-border bg-muted/20 text-muted-foreground">
                  <UsersRound className="size-3.5" />
                </span>
                <span className="min-w-0 flex-1">
                  <span
                    className={cn(
                      "block truncate text-xs text-foreground",
                      value === null && "text-brand"
                    )}
                  >
                    All People & Keys
                  </span>
                  <span className="mt-0.5 block truncate text-[11px] text-muted-foreground">
                    Organization-Wide Activity
                  </span>
                </span>
                <span className="shrink-0 text-[11px] text-muted-foreground">
                  All Activity
                </span>
              </button>
            ) : null}
            {visibleOptions.map((option) => {
              const selectedOption = option.value === value;
              const Icon = option.kind === "person" ? UserRound : KeyRound;
              return (
                <button
                  key={option.value}
                  type="button"
                  onClick={() => {
                    onChange(option.value);
                    setOpen(false);
                  }}
                  aria-current={selectedOption ? "true" : undefined}
                  className={cn(
                    "flex min-h-14 w-full min-w-0 items-center gap-3 border-b border-border px-3 py-2.5 text-left last:border-b-0 hover:bg-muted/20 focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-inset focus-visible:ring-ring",
                    selectedOption && "bg-muted/30"
                  )}
                >
                  <span className="flex size-8 shrink-0 items-center justify-center rounded-md border border-border bg-muted/20 text-muted-foreground">
                    <Icon className="size-3.5" />
                  </span>
                  <span className="min-w-0 flex-1">
                    <span
                      className={cn(
                        "block truncate text-xs text-foreground",
                        selectedOption && "text-brand"
                      )}
                    >
                      {option.label}
                      {option.currentUser ? " (You)" : ""}
                    </span>
                    <span className="mt-0.5 block truncate text-[11px] text-muted-foreground">
                      {option.detail}
                    </span>
                  </span>
                  <span className="shrink-0 text-[11px] text-muted-foreground">
                    {option.kind === "person" ? "Person" : "API Key"}
                  </span>
                </button>
              );
            })}
            {visibleOptions.length === 0 ? (
              <p className="px-4 py-10 text-center text-sm text-muted-foreground">
                No People Or API Keys Found.
              </p>
            ) : null}
          </div>
        </DialogPrimitive.Content>
      </DialogPrimitive.Portal>
    </DialogPrimitive.Root>
  );
}

import { useId, useMemo, useState, type FormEvent } from "react";
import * as DialogPrimitive from "@radix-ui/react-dialog";
import { Search, SlidersHorizontal, X } from "lucide-react";

import { HelpTooltip } from "@/components/EvalFormSections";
import { Button } from "@/components/ui/button";
import { Checkbox } from "@/components/ui/checkbox";
import {
  DIALOG_CONTENT_CLASS,
  DIALOG_OVERLAY_CLASS,
} from "@/components/ui/dialog-classes";
import { Input } from "@/components/ui/input";
import { cn } from "@/lib/utils";

export type MultiSelectOption = {
  value: string;
  label: string;
  detail?: string;
  countsTowardLimit?: boolean;
};

export function SearchableMultiSelect({
  value,
  options,
  onChange,
  title,
  description,
  allLabel,
  countLabel,
  ariaLabel,
  className,
  allWhenEmpty = false,
  maxSelections,
}: {
  value: string[];
  options: MultiSelectOption[];
  onChange: (value: string[]) => void;
  title: string;
  description: string;
  allLabel: string;
  countLabel: string;
  ariaLabel: string;
  className?: string;
  allWhenEmpty?: boolean;
  maxSelections?: number;
}) {
  const [open, setOpen] = useState(false);
  const [query, setQuery] = useState("");
  const [draft, setDraft] = useState(value);
  const searchId = useId();
  const isAllSelected = allWhenEmpty
    ? value.length === 0 || value.length === options.length
    : value.length === options.length;

  const visibleOptions = useMemo(() => {
    const normalizedQuery = query.trim().toLowerCase();
    if (!normalizedQuery) return options;
    return options.filter((option) =>
      `${option.label} ${option.detail ?? ""}`.toLowerCase().includes(normalizedQuery)
    );
  }, [options, query]);
  const committedOptions = useMemo(
    () => options.filter((option) => value.includes(option.value)),
    [options, value],
  );
  const selectedOptions = useMemo(
    () => options.filter((option) => draft.includes(option.value)),
    [draft, options]
  );
  const limitedSelectedCount = selectedOptions.filter(
    (option) => option.countsTowardLimit !== false,
  ).length;
  const committedLimitedCount = committedOptions.filter(
    (option) => option.countsTowardLimit !== false,
  ).length;
  const committedExemptLabels = committedOptions
    .filter((option) => option.countsTowardLimit === false)
    .map((option) => option.label);
  const selectedExemptLabels = selectedOptions
    .filter((option) => option.countsTowardLimit === false)
    .map((option) => option.label);
  const triggerLabel = committedExemptLabels.length
    ? committedLimitedCount === 0
      ? committedExemptLabels.join(" + ")
      : `${committedExemptLabels.join(" + ")} + ${committedLimitedCount} ${countLabel}`
    : isAllSelected
      ? allLabel
      : value.length === 0
        ? `No ${countLabel}`
        : value.length === 1
          ? options.find((option) => option.value === value[0])?.label ??
            `1 ${countLabel}`
          : `${value.length} ${countLabel}`;
  const selectionLimitReached =
    maxSelections !== undefined && limitedSelectedCount >= maxSelections;

  const capSelections = (values: string[]) => {
    let limitedCount = 0;
    return options
      .filter((option) => values.includes(option.value))
      .filter((option) => {
        if (option.countsTowardLimit === false || maxSelections === undefined) {
          return true;
        }
        limitedCount += 1;
        return limitedCount <= maxSelections;
      })
      .map((option) => option.value);
  };

  const handleOpenChange = (nextOpen: boolean) => {
    if (nextOpen) {
      const nextDraft =
        allWhenEmpty && value.length === 0
          ? options.map((option) => option.value)
          : value;
      setDraft(capSelections(nextDraft));
      setQuery("");
    }
    setOpen(nextOpen);
  };

  const toggle = (optionValue: string) => {
    setDraft((current) => {
      if (current.includes(optionValue)) {
        return current.filter((candidate) => candidate !== optionValue);
      }
      const option = options.find(
        (candidate) => candidate.value === optionValue,
      );
      const currentLimitedCount = options.filter(
        (candidate) =>
          candidate.countsTowardLimit !== false &&
          current.includes(candidate.value),
      ).length;
      if (
        option?.countsTowardLimit !== false &&
        maxSelections !== undefined &&
        currentLimitedCount >= maxSelections
      ) {
        return current;
      }
      return [...current, optionValue];
    });
  };

  const apply = (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    const normalized = options
      .filter((option) => draft.includes(option.value))
      .map((option) => option.value);
    onChange(
      allWhenEmpty && normalized.length === options.length ? [] : normalized
    );
    setOpen(false);
  };

  return (
    <DialogPrimitive.Root open={open} onOpenChange={handleOpenChange}>
      <DialogPrimitive.Trigger asChild>
        <Button
          type="button"
          variant="outline"
          aria-label={ariaLabel}
          className={cn(
            "h-8 justify-between gap-3 px-2 text-xs",
            !isAllSelected && "text-brand",
            className
          )}
        >
          <span className="min-w-0 truncate text-left">{triggerLabel}</span>
          <SlidersHorizontal className="size-3.5 shrink-0 opacity-60" />
        </Button>
      </DialogPrimitive.Trigger>
      <DialogPrimitive.Portal>
        <DialogPrimitive.Overlay className={DIALOG_OVERLAY_CLASS} />
        <DialogPrimitive.Content
          aria-describedby={undefined}
          className={cn(
            DIALOG_CONTENT_CLASS,
            "flex max-h-[min(42rem,calc(100dvh-2rem))] max-w-4xl flex-col overflow-hidden border border-border"
          )}
        >
          <div className="flex items-center justify-between gap-4">
            <div className="inline-flex min-w-0 items-center gap-1.5">
              <DialogPrimitive.Title className="text-base font-medium text-foreground">
                {title}
              </DialogPrimitive.Title>
              <HelpTooltip label={`About ${title}`}>{description}</HelpTooltip>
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

          <form onSubmit={apply} className="flex min-h-0 flex-1 flex-col">
            <div className="mt-5 grid min-h-0 flex-1 overflow-y-auto border-y border-border md:grid-cols-2 md:overflow-hidden">
              <section className="min-w-0 py-4 md:flex md:min-h-0 md:flex-col md:pr-5">
                <label htmlFor={searchId} className="sr-only">
                  Search {countLabel}
                </label>
                <div className="relative">
                  <Search className="pointer-events-none absolute left-3 top-1/2 size-4 -translate-y-1/2 text-muted-foreground" />
                  <Input
                    id={searchId}
                    value={query}
                    onChange={(event) => setQuery(event.target.value)}
                    placeholder={`Search ${countLabel}`}
                    className="pl-9"
                    autoFocus
                  />
                </div>

                <div className="mt-3 flex items-center justify-between gap-3 text-xs">
                  <span className="text-muted-foreground">
                    {visibleOptions.length} Available
                  </span>
                  <button
                    type="button"
                    onClick={() =>
                      setDraft(
                        capSelections(options.map((option) => option.value))
                      )
                    }
                    className="text-foreground hover:text-brand focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-ring"
                  >
                    {maxSelections !== undefined && options.length > maxSelections
                      ? `Select Up to ${maxSelections}`
                      : "Select All"}
                  </button>
                </div>

                <fieldset className="mt-3 max-h-72 space-y-1 overflow-y-auto py-1 [scrollbar-width:none] md:min-h-0 md:max-h-none md:flex-1 [&::-webkit-scrollbar]:hidden">
                  <legend className="sr-only">Available {countLabel}</legend>
                  {visibleOptions.length ? (
                    visibleOptions.map((option) => {
                      const checked = draft.includes(option.value);
                      const disabled =
                        !checked &&
                        option.countsTowardLimit !== false &&
                        selectionLimitReached;
                      return (
                        <label
                          key={option.value}
                          className={cn(
                            "grid cursor-pointer grid-cols-[1rem_minmax(0,1fr)] items-center gap-3 px-3 py-2 hover:bg-accent/60",
                            checked && "bg-accent",
                            disabled && "cursor-not-allowed opacity-50"
                          )}
                        >
                          <Checkbox
                            checked={checked}
                            disabled={disabled}
                            onChange={() => toggle(option.value)}
                          />
                          <OptionText option={option} />
                        </label>
                      );
                    })
                  ) : (
                    <p className="px-3 py-8 text-center text-sm text-muted-foreground">
                      No {countLabel} Found.
                    </p>
                  )}
                </fieldset>
              </section>

              <section className="min-w-0 border-t border-border py-4 md:flex md:min-h-0 md:flex-col md:border-l md:border-t-0 md:pl-5">
                <div className="flex items-center justify-between gap-3 text-xs">
                  <h3 className="font-medium text-foreground">
                    Selected (
                    {maxSelections === undefined
                      ? selectedOptions.length
                      : `${selectedExemptLabels.length ? `${selectedExemptLabels.join(" + ")} + ` : ""}${limitedSelectedCount} of ${maxSelections}`}
                    )
                  </h3>
                  <button
                    type="button"
                    onClick={() => setDraft([])}
                    disabled={selectedOptions.length === 0}
                    className="text-foreground hover:text-brand focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-ring disabled:pointer-events-none disabled:opacity-40"
                  >
                    Clear
                  </button>
                </div>
                <div className="mt-3 max-h-80 space-y-1 overflow-y-auto py-1 [scrollbar-width:none] md:min-h-0 md:max-h-none md:flex-1 [&::-webkit-scrollbar]:hidden">
                  {selectedOptions.length ? (
                    selectedOptions.map((option) => (
                      <div
                        key={option.value}
                        className="grid grid-cols-[minmax(0,1fr)_2rem] items-center gap-3 px-3 py-2"
                      >
                        <OptionText option={option} />
                        <button
                          type="button"
                          onClick={() => toggle(option.value)}
                          aria-label={`Remove ${option.label}`}
                          className="inline-flex size-8 items-center justify-center rounded-md text-muted-foreground hover:bg-accent hover:text-foreground focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-ring"
                        >
                          <X className="size-3.5" />
                        </button>
                      </div>
                    ))
                  ) : (
                    <p className="px-3 py-8 text-center text-sm text-muted-foreground text-pretty">
                      Select items from the list to add them here.
                    </p>
                  )}
                </div>
              </section>
            </div>

            <div className="mt-5 flex shrink-0 justify-end gap-2">
              <Button type="button" variant="outline" onClick={() => setOpen(false)}>
                Cancel
              </Button>
              <Button type="submit">Apply</Button>
            </div>
          </form>
        </DialogPrimitive.Content>
      </DialogPrimitive.Portal>
    </DialogPrimitive.Root>
  );
}

function OptionText({ option }: { option: MultiSelectOption }) {
  return (
    <span className="min-w-0">
      <span className="block truncate text-sm text-foreground">
        {option.label}
      </span>
      {option.detail ? (
        <span className="block truncate text-xs text-muted-foreground">
          {option.detail}
        </span>
      ) : null}
    </span>
  );
}

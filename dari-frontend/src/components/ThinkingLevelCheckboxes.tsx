import { Checkbox } from "@/components/ui/checkbox";
import type { ReasoningEffort } from "@/lib/auth";
import { cn } from "@/lib/utils";
import { THINKING_LEVEL_OPTIONS } from "@/routes/routerModels";

export function ThinkingLevelCheckboxes({
  value,
  onChange,
  disabled = false,
  readOnly = false,
}: {
  value: readonly ReasoningEffort[];
  onChange?: (value: ReasoningEffort[]) => void;
  disabled?: boolean;
  readOnly?: boolean;
}) {
  const selected = new Set(value);
  const controlsDisabled = disabled || readOnly;

  return (
    <div className="grid w-full grid-cols-2 gap-2 sm:grid-cols-4">
      {THINKING_LEVEL_OPTIONS.map((option) => {
        const checked = selected.has(option.value);
        return (
          <label
            key={option.value}
            className={cn(
              "flex min-h-9 items-center gap-2 border border-border bg-muted/20 px-2.5 py-2 text-xs text-foreground",
              !controlsDisabled && "cursor-pointer hover:bg-muted/30",
            )}
            onClick={readOnly ? (event) => event.preventDefault() : undefined}
          >
            <Checkbox
              checked={checked}
              disabled={disabled}
              tabIndex={readOnly ? -1 : undefined}
              aria-readonly={readOnly}
              aria-label={`${option.label} Thinking`}
              onChange={() => {
                if (!onChange || controlsDisabled) return;
                onChange(
                  checked
                    ? value.filter((level) => level !== option.value)
                    : [...value, option.value],
                );
              }}
            />
            <span>{option.label}</span>
          </label>
        );
      })}
    </div>
  );
}

import { cn } from "@/lib/utils";

type PickerItem<T extends string> = { value: T; label: string };

export function OnboardingPicker<T extends string>({
  ariaLabel,
  items,
  value,
  onChange,
  className,
}: {
  className?: string;
  ariaLabel: string;
  items: readonly PickerItem<T>[];
  value: T;
  onChange: (value: T) => void;
}) {
  return (
    <div
      role="group"
      aria-label={ariaLabel}
      className={cn("inline-flex divide-x divide-border overflow-hidden rounded-md border border-input text-[13px]", className)}
    >
      {items.map((item) => (
        <button
          key={item.value}
          type="button"
          aria-pressed={value === item.value}
          onClick={() => onChange(item.value)}
          className={cn(
            "px-3 py-1.5 transition-colors focus-visible:z-10 focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-ring",
            value === item.value
              ? "bg-accent text-foreground"
              : "text-muted-foreground hover:text-foreground",
          )}
        >
          {item.label}
        </button>
      ))}
    </div>
  );
}

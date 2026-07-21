import * as React from "react";
import { ChevronDown } from "lucide-react";

import { Button } from "@/components/ui/button";
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuRadioGroup,
  DropdownMenuRadioItem,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu";
import { cn } from "@/lib/utils";

type DropdownSelectOption = {
  value: string;
  label: React.ReactNode;
  disabled?: boolean;
};

type DropdownSelectProps = {
  value: string;
  onValueChange: (value: string) => void;
  options: readonly DropdownSelectOption[];
  ariaLabel: string;
  disabled?: boolean;
  placeholder?: React.ReactNode;
  className?: string;
  contentClassName?: string;
  align?: "start" | "center" | "end";
  selectedOptionStyle?: "checkmark" | "accent";
};

export function DropdownSelect({
  value,
  onValueChange,
  options,
  ariaLabel,
  disabled = false,
  placeholder = "Select…",
  className,
  contentClassName,
  align = "start",
  selectedOptionStyle = "checkmark",
}: DropdownSelectProps) {
  const selected = options.find((option) => option.value === value);

  return (
    <DropdownMenu>
      <DropdownMenuTrigger asChild>
        <Button
          type="button"
          variant="outline"
          disabled={disabled}
          aria-label={ariaLabel}
          className={cn("justify-between gap-3", className)}
        >
          <span className="min-w-0 truncate text-left">
            {selected?.label ?? placeholder}
          </span>
          <ChevronDown
            className="h-4 w-4 shrink-0 opacity-50"
            aria-hidden="true"
          />
        </Button>
      </DropdownMenuTrigger>
      <DropdownMenuContent
        align={align}
        className={cn(
          "max-h-72 w-[var(--radix-dropdown-menu-trigger-width)] overflow-y-auto",
          contentClassName
        )}
      >
        <DropdownMenuRadioGroup value={value} onValueChange={onValueChange}>
          {options.map((option) => (
            <DropdownMenuRadioItem
              key={option.value}
              value={option.value}
              disabled={option.disabled}
              className={cn(
                selectedOptionStyle === "accent" &&
                  "pl-2 data-[state=checked]:text-brand [&>span:first-child]:hidden"
              )}
            >
              <span className="truncate">{option.label}</span>
            </DropdownMenuRadioItem>
          ))}
        </DropdownMenuRadioGroup>
      </DropdownMenuContent>
    </DropdownMenu>
  );
}

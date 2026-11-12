import type { ReactNode } from "react";

import { cn } from "@/lib/utils";

export function TabButton({
  active,
  disabled,
  onClick,
  children,
}: {
  active: boolean;
  disabled?: boolean;
  onClick: () => void;
  children: ReactNode;
}) {
  return (
    <button
      type="button"
      onClick={onClick}
      disabled={disabled}
      className={cn(
        "-mb-px border-b-2 px-0.5 pb-2.5 text-sm transition-colors",
        active
          ? "border-brand font-medium text-foreground"
          : disabled
            ? "border-transparent text-muted-foreground/50"
            : "border-transparent text-muted-foreground hover:text-foreground"
      )}
    >
      {children}
    </button>
  );
}

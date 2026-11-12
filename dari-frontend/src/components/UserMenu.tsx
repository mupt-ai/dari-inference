import { useRef, useState } from "react";

import { useClickOutside } from "@/hooks/useClickOutside";
import { cn } from "@/lib/utils";

type Props = {
  email: string;
  displayName: string | null;
  onSignOut: () => void;
};

export default function UserMenu({ email, displayName, onSignOut }: Props) {
  const [open, setOpen] = useState(false);
  const rootRef = useRef<HTMLDivElement>(null);

  useClickOutside(rootRef, open, () => setOpen(false));

  const initial = (displayName || email || "?").trim().charAt(0).toUpperCase();

  return (
    <div ref={rootRef} className="relative">
      <button
        type="button"
        onClick={() => setOpen((v) => !v)}
        aria-haspopup="menu"
        aria-expanded={open}
        className={cn(
          "flex h-8 w-8 items-center justify-center rounded-full border border-input bg-muted text-[13px] font-medium text-foreground",
          "transition-colors hover:border-foreground/40 focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-ring"
        )}
      >
        {initial}
      </button>

      {open && (
        <div
          role="menu"
          className="absolute right-0 top-full z-20 mt-2 w-72 overflow-hidden rounded-lg border border-border bg-popover shadow-lg shadow-black/40"
        >
          <div className="flex items-center gap-3 border-b border-border p-3">
            <div className="flex h-9 w-9 shrink-0 items-center justify-center rounded-full border border-input bg-muted text-sm font-medium text-foreground">
              {initial}
            </div>
            <div className="min-w-0">
              <div className="truncate text-sm font-medium">
                {displayName ?? email.split("@")[0]}
              </div>
              <div className="truncate text-xs text-muted-foreground">
                {email}
              </div>
            </div>
          </div>
          <button
            type="button"
            role="menuitem"
            onClick={() => {
              setOpen(false);
              onSignOut();
            }}
            className="flex w-full items-center gap-2 px-3 py-2.5 text-left text-sm text-muted-foreground hover:bg-foreground/10 hover:text-foreground"
          >
            <svg
              aria-hidden
              viewBox="0 0 16 16"
              className="h-4 w-4"
            >
              <path
                d="M10 4V2H3v12h7v-2M7 8h8m0 0-2.5-2.5M15 8l-2.5 2.5"
                fill="none"
                stroke="currentColor"
                strokeWidth="1.25"
                strokeLinecap="round"
                strokeLinejoin="round"
              />
            </svg>
            Sign Out
          </button>
        </div>
      )}
    </div>
  );
}

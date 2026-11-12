import { type FormEvent, useRef, useState } from "react";

import { useClickOutside } from "@/hooks/useClickOutside";
import type { Organization } from "@/lib/auth";
import { cn, errorMessage } from "@/lib/utils";

type Props = {
  organizations: Organization[];
  currentOrgId: string;
  onSwitch: (organizationId: string) => void | Promise<void>;
  onCreate: (name: string) => Promise<Organization>;
};

export default function OrgSwitcher({
  organizations,
  currentOrgId,
  onSwitch,
  onCreate,
}: Props) {
  const [open, setOpen] = useState(false);
  const [creating, setCreating] = useState(false);
  const [newName, setNewName] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const rootRef = useRef<HTMLDivElement>(null);

  const currentOrg = organizations.find((org) => org.id === currentOrgId);

  useClickOutside(rootRef, open, () => {
    setOpen(false);
    setCreating(false);
    setError(null);
  });

  const handleCreate = async (event: FormEvent) => {
    event.preventDefault();
    const name = newName.trim();
    if (!name) return;
    setBusy(true);
    setError(null);
    try {
      const created = await onCreate(name);
      await onSwitch(created.id);
      setNewName("");
      setCreating(false);
      setOpen(false);
    } catch (e) {
      setError(errorMessage(e));
    } finally {
      setBusy(false);
    }
  };

  return (
    <div ref={rootRef} className="relative w-full">
      <button
        type="button"
        onClick={() => setOpen((v) => !v)}
        className={cn(
          "flex h-9 w-full min-w-0 items-center gap-2 rounded-md border border-input bg-transparent px-3 text-sm",
          "transition-colors hover:border-foreground/40 hover:bg-accent focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-ring"
        )}
      >
        <span className="min-w-0 flex-1 truncate text-left">
          {currentOrg?.name ?? "—"}
        </span>
        <svg
          aria-hidden
          viewBox="0 0 12 12"
          className="h-3 w-3 shrink-0 text-muted-foreground"
        >
          <path
            d="M2 4.5l4 4 4-4"
            fill="none"
            stroke="currentColor"
            strokeWidth="1.25"
          />
        </svg>
      </button>

      {open && (
        <div className="absolute bottom-0 left-full z-20 ml-2 w-64 overflow-hidden rounded-lg border border-border bg-popover shadow-lg shadow-black/40">
          <ul className="max-h-64 overflow-auto">
            {organizations.map((org) => {
              const isCurrent = org.id === currentOrgId;
              return (
                <li key={org.id}>
                  <button
                    type="button"
                    onClick={() => {
                      onSwitch(org.id);
                      setOpen(false);
                    }}
                    className={cn(
                      "flex w-full items-center gap-3 px-3 py-2 text-left text-sm hover:bg-foreground/10",
                      isCurrent && "bg-foreground/5"
                    )}
                  >
                    <span className="min-w-0 flex-1 truncate">{org.name}</span>
                    {isCurrent && (
                      <svg
                        aria-hidden
                        viewBox="0 0 12 12"
                        className="h-3 w-3 shrink-0"
                      >
                        <path
                          d="M2.5 6.5l2.5 2.5 4.5-5"
                          fill="none"
                          stroke="currentColor"
                          strokeWidth="1.5"
                        />
                      </svg>
                    )}
                  </button>
                </li>
              );
            })}
          </ul>

          <div className="border-t border-border">
            {creating ? (
              <form onSubmit={handleCreate} className="flex flex-col gap-2 p-3">
                <input
                  autoFocus
                  type="text"
                  value={newName}
                  onChange={(e) => setNewName(e.target.value)}
                  placeholder="Organization Name"
                  aria-label="Organization Name"
                  disabled={busy}
                  className="h-8 rounded-md border border-input bg-background px-2 text-sm placeholder:text-faint focus:border-ring focus:outline-none focus:ring-1 focus:ring-ring"
                />
                {error ? (
                  <div role="alert" className="text-xs text-destructive-foreground">
                    {error}
                  </div>
                ) : null}
                <div className="flex gap-2">
                  <button
                    type="submit"
                    disabled={busy || newName.trim().length === 0}
                    className="h-8 flex-1 rounded-md bg-primary px-2 text-[13px] font-medium text-primary-foreground hover:bg-primary/90 disabled:opacity-50"
                  >
                    {busy ? "Creating…" : "Create"}
                  </button>
                  <button
                    type="button"
                    disabled={busy}
                    onClick={() => {
                      setCreating(false);
                      setNewName("");
                      setError(null);
                    }}
                    className="h-8 rounded-md border border-input bg-transparent px-2.5 text-[13px] font-medium hover:bg-foreground/10 disabled:opacity-50"
                  >
                    Cancel
                  </button>
                </div>
              </form>
            ) : (
              <button
                type="button"
                onClick={() => {
                  setCreating(true);
                  setError(null);
                }}
                className="flex w-full items-center gap-2 px-3 py-2.5 text-left text-sm text-muted-foreground hover:bg-foreground/10 hover:text-foreground"
              >
                <span className="text-base leading-none">+</span>
                New Organization
              </button>
            )}
          </div>
        </div>
      )}
    </div>
  );
}

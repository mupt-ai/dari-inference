import { useEffect, useRef, useState } from "react";

import type { Organization } from "@/lib/auth";
import { cn } from "@/lib/utils";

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

  useEffect(() => {
    if (!open) return;
    const handleOutside = (event: MouseEvent) => {
      if (
        rootRef.current &&
        !rootRef.current.contains(event.target as Node)
      ) {
        setOpen(false);
        setCreating(false);
        setError(null);
      }
    };
    document.addEventListener("mousedown", handleOutside);
    return () => document.removeEventListener("mousedown", handleOutside);
  }, [open]);

  const handleCreate = async (event: React.FormEvent) => {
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
      setError(e instanceof Error ? e.message : String(e));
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
          "flex h-9 w-full min-w-0 items-center gap-2 border border-border bg-transparent px-3 text-sm",
          "hover:bg-accent focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-ring"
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
        <div className="absolute bottom-0 left-full z-20 ml-2 w-64 border border-border bg-card shadow-lg">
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
                      "flex w-full items-center gap-3 px-3 py-2 text-left text-sm hover:bg-accent",
                      isCurrent && "bg-accent/40"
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
                  placeholder="Organization name"
                  disabled={busy}
                  className="h-8 border border-border bg-background px-2 text-sm focus:outline-none focus:ring-1 focus:ring-ring"
                />
                {error && (
                  <div className="text-xs text-destructive-foreground">
                    {error}
                  </div>
                )}
                <div className="flex gap-2">
                  <button
                    type="submit"
                    disabled={busy || newName.trim().length === 0}
                    className="h-8 flex-1 bg-primary px-2 text-xs text-primary-foreground hover:bg-primary/90 disabled:opacity-50"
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
                    className="h-8 border border-border bg-transparent px-2 text-xs hover:bg-accent disabled:opacity-50"
                  >
                    Cancel
                  </button>
                </div>
              </form>
            ) : (
              <button
                type="button"
                onClick={() => setCreating(true)}
                className="flex w-full items-center gap-2 px-3 py-2 text-left text-sm text-muted-foreground hover:bg-accent hover:text-foreground"
              >
                <span className="text-base leading-none">+</span>
                New organization
              </button>
            )}
          </div>
        </div>
      )}
    </div>
  );
}

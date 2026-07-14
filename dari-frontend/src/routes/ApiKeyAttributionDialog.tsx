import { useMemo, useState, type FormEvent } from "react";
import * as DialogPrimitive from "@radix-ui/react-dialog";
import { Check, Search, X } from "lucide-react";

import { Button } from "@/components/ui/button";
import {
  DIALOG_CONTENT_CLASS,
  DIALOG_OVERLAY_CLASS,
} from "@/components/ui/dialog-classes";
import { Input } from "@/components/ui/input";
import type { OrganizationApiKey, OrganizationMember } from "@/lib/auth";
import { cn } from "@/lib/utils";

type Props = {
  apiKey: OrganizationApiKey;
  members: OrganizationMember[];
  saving: boolean;
  error: string | null;
  onOpenChange: (open: boolean) => void;
  onSave: (userId: string | null) => void;
};

export function ApiKeyAttributionDialog({
  apiKey,
  members,
  saving,
  error,
  onOpenChange,
  onSave,
}: Props) {
  const [query, setQuery] = useState("");
  const [selectedUserId, setSelectedUserId] = useState<string | null>(
    apiKey.attributed_to_user_id
  );

  const filteredMembers = useMemo(() => {
    const normalizedQuery = query.trim().toLowerCase();
    if (!normalizedQuery) return members;
    return members.filter((member) =>
      `${member.display_name ?? ""} ${member.email}`
        .toLowerCase()
        .includes(normalizedQuery)
    );
  }, [members, query]);

  const unchanged = selectedUserId === apiKey.attributed_to_user_id;

  const handleSubmit = (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    if (!saving && !unchanged) onSave(selectedUserId);
  };

  return (
    <DialogPrimitive.Root open onOpenChange={onOpenChange}>
      <DialogPrimitive.Portal>
        <DialogPrimitive.Overlay className={DIALOG_OVERLAY_CLASS} />
        <DialogPrimitive.Content
          className={cn(
            DIALOG_CONTENT_CLASS,
            "max-h-[min(42rem,calc(100vh-2rem))] max-w-lg overflow-hidden border border-border"
          )}
        >
          <div className="mb-5 flex items-start justify-between gap-4">
            <div className="min-w-0">
              <DialogPrimitive.Title className="text-balance text-base font-medium text-foreground">
                Assign API Key
              </DialogPrimitive.Title>
              <DialogPrimitive.Description className="mt-1 text-pretty text-sm text-muted-foreground">
                Assign {apiKey.label} to the teammate using it.
              </DialogPrimitive.Description>
            </div>
            <DialogPrimitive.Close asChild>
              <button
                type="button"
                aria-label="Close"
                disabled={saving}
                className="-mr-2 -mt-2 inline-flex size-8 shrink-0 items-center justify-center text-muted-foreground hover:bg-accent hover:text-foreground disabled:pointer-events-none disabled:opacity-50"
              >
                <X className="size-4" aria-hidden="true" />
              </button>
            </DialogPrimitive.Close>
          </div>

          <form onSubmit={handleSubmit}>
            <label htmlFor="api-key-member-search" className="sr-only">
              Search Teammates
            </label>
            <div className="relative mb-3">
              <Search className="pointer-events-none absolute left-3 top-1/2 size-4 -translate-y-1/2 text-muted-foreground" aria-hidden="true" />
              <Input
                id="api-key-member-search"
                value={query}
                onChange={(event) => setQuery(event.target.value)}
                placeholder="Search Teammates"
                className="pl-9"
                disabled={saving}
                autoFocus
              />
            </div>

            <fieldset
              className="max-h-72 space-y-1 overflow-y-auto border-y border-border py-2"
              disabled={saving}
            >
              <legend className="sr-only">Teammates</legend>
              {filteredMembers.length ? (
                filteredMembers.map((member) => (
                  <label
                    key={member.user_id}
                    className={cn(
                      "grid cursor-pointer grid-cols-[1rem_minmax(0,1fr)] items-center gap-3 px-3 py-2 hover:bg-accent/60",
                      selectedUserId === member.user_id && "bg-accent"
                    )}
                  >
                    <span className="relative inline-flex size-4 shrink-0">
                      <input
                        type="radio"
                        name="attributed-team-member"
                        value={member.user_id}
                        checked={selectedUserId === member.user_id}
                        onChange={() => setSelectedUserId(member.user_id)}
                        className="peer absolute inset-0 size-4 cursor-pointer opacity-0 disabled:cursor-not-allowed"
                      />
                      <span
                        aria-hidden="true"
                        className="pointer-events-none flex size-4 items-center justify-center rounded border border-muted-foreground/40 bg-muted/20 transition-colors peer-checked:border-muted-foreground/70 peer-checked:bg-muted peer-checked:[&>svg]:opacity-100 peer-focus-visible:outline-none peer-focus-visible:ring-1 peer-focus-visible:ring-ring"
                      >
                        <Check className="size-3 text-foreground opacity-0 transition-opacity" />
                      </span>
                    </span>
                    <span className="min-w-0">
                      <span className="block truncate text-sm text-foreground">
                        {memberName(member)}
                      </span>
                      {member.display_name && (
                        <span className="block truncate text-xs text-muted-foreground">
                          {member.email}
                        </span>
                      )}
                    </span>
                  </label>
                ))
              ) : (
                <p className="px-3 py-6 text-center text-sm text-muted-foreground">
                  No teammates found.
                </p>
              )}
            </fieldset>

            {error && (
              <p className="mt-3 text-xs text-destructive-foreground" role="alert">
                {error}
              </p>
            )}

            <div className="mt-5 flex flex-wrap items-center justify-between gap-2">
              <Button
                type="button"
                variant="ghost"
                onClick={() => setSelectedUserId(null)}
                disabled={saving || selectedUserId === null}
              >
                Clear Assignment
              </Button>
              <div className="flex gap-2">
                <Button
                  type="button"
                  variant="outline"
                  onClick={() => onOpenChange(false)}
                  disabled={saving}
                >
                  Cancel
                </Button>
                <Button type="submit" disabled={saving || unchanged}>
                  {saving ? "Saving…" : "Save Assignment"}
                </Button>
              </div>
            </div>
          </form>
        </DialogPrimitive.Content>
      </DialogPrimitive.Portal>
    </DialogPrimitive.Root>
  );
}

function memberName(member: { display_name: string | null; email: string }): string {
  return member.display_name?.trim() || member.email;
}

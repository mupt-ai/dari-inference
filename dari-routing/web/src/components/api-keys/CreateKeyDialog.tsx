import type { FormEvent } from "react";
import * as DialogPrimitive from "@radix-ui/react-dialog";
import { X } from "lucide-react";

import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { ROUTING_API_KEY_LABEL_MAX_LENGTH } from "@/lib/api-key-limits";

type Props = {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  label: string;
  onLabelChange: (value: string) => void;
  creating: boolean;
  createError: string | null;
  onSubmit: (event: FormEvent<HTMLFormElement>) => void;
};

export default function CreateKeyDialog({
  open,
  onOpenChange,
  label,
  onLabelChange,
  creating,
  createError,
  onSubmit,
}: Props) {
  return (
    <DialogPrimitive.Root open={open} onOpenChange={onOpenChange}>
      <DialogPrimitive.Portal>
        <DialogPrimitive.Overlay className="fixed inset-0 z-50 bg-black/70" />
        <DialogPrimitive.Content className="fixed left-1/2 top-1/2 z-50 w-[calc(100vw-2rem)] max-w-md -translate-x-1/2 -translate-y-1/2 border border-border bg-card p-6 shadow-lg focus:outline-none">
          <div className="mb-5 flex items-start justify-between gap-4">
            <div>
              <DialogPrimitive.Title className="text-base font-medium text-foreground">
                Create Routing API Key
              </DialogPrimitive.Title>
              <DialogPrimitive.Description className="mt-2 text-sm text-muted-foreground">
                Issue a key for scripts, CI, or other programmatic clients.
              </DialogPrimitive.Description>
            </div>
            <button
              type="button"
              aria-label="Close"
              onClick={() => onOpenChange(false)}
              disabled={creating}
              className="-mr-2 -mt-2 inline-flex h-8 w-8 shrink-0 items-center justify-center text-muted-foreground hover:bg-accent hover:text-foreground disabled:pointer-events-none disabled:opacity-50"
            >
              <X className="h-4 w-4" />
            </button>
          </div>

          <form onSubmit={onSubmit} className="space-y-4">
            <div className="space-y-2">
              <label htmlFor="api-key-label" className="text-sm font-medium">
                Label
              </label>
              <Input
                id="api-key-label"
                value={label}
                onChange={(event) => onLabelChange(event.target.value)}
                placeholder="e.g. local dev"
                disabled={creating}
                maxLength={ROUTING_API_KEY_LABEL_MAX_LENGTH}
                autoFocus
              />
              <p className="text-xs text-muted-foreground">
                Maximum {ROUTING_API_KEY_LABEL_MAX_LENGTH} characters.
              </p>
            </div>

            {createError ? (
              <p className="text-xs text-destructive-foreground">
                {createError}
              </p>
            ) : null}

            <p className="text-xs leading-5 text-muted-foreground">
              The full key will only be shown once after creation.
            </p>

            <div className="flex justify-end gap-2 pt-1">
              <Button
                type="button"
                variant="outline"
                onClick={() => onOpenChange(false)}
                disabled={creating}
              >
                Cancel
              </Button>
              <Button
                type="submit"
                disabled={
                  creating ||
                  !label.trim() ||
                  label.trim().length > ROUTING_API_KEY_LABEL_MAX_LENGTH
                }
              >
                {creating ? "Creating..." : "Create Key"}
              </Button>
            </div>
          </form>
        </DialogPrimitive.Content>
      </DialogPrimitive.Portal>
    </DialogPrimitive.Root>
  );
}

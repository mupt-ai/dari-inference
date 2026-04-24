import { useState } from "react";
import { useOutletContext } from "react-router-dom";

import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from "@/components/ui/card";
import { ConfirmDialog } from "@/components/ui/confirm-dialog";
import type { AppContext } from "@/routes/AppLayout";

export default function Settings() {
  const ctx = useOutletContext<AppContext>();
  const [confirmOpen, setConfirmOpen] = useState(false);
  const [deleting, setDeleting] = useState(false);
  const [deleteError, setDeleteError] = useState<string | null>(null);

  const isPersonal = ctx.currentOrg.is_personal;
  const isOnlyOrg = ctx.organizations.length <= 1;
  const canDelete = !isPersonal && !isOnlyOrg;
  const disabledReason = isPersonal
    ? "Personal organizations can't be deleted."
    : isOnlyOrg
      ? "You can't delete your only organization."
      : null;

  const handleConfirm = async () => {
    setDeleting(true);
    setDeleteError(null);
    try {
      await ctx.onDeleteOrg(ctx.currentOrg.id);
      setConfirmOpen(false);
    } catch (e) {
      setDeleteError(e instanceof Error ? e.message : String(e));
    } finally {
      setDeleting(false);
    }
  };

  const handleDialogOpenChange = (open: boolean) => {
    if (!open && !deleting) {
      setConfirmOpen(false);
      setDeleteError(null);
    }
  };

  return (
    <div className="px-6 py-6">
      <div className="mb-6">
        <h1 className="text-xl font-medium">Settings</h1>
        <p className="mt-1 text-sm text-muted-foreground">
          Manage {ctx.currentOrg.name}.
        </p>
      </div>

      <div className="flex flex-col gap-6">
        <Card>
          <CardHeader>
            <CardTitle>Organization</CardTitle>
            <CardDescription>
              Details about the organization you're currently viewing.
            </CardDescription>
          </CardHeader>
          <CardContent className="flex flex-col gap-2 text-xs text-muted-foreground">
            <div>
              <span className="uppercase tracking-widest">name</span>{" "}
              <span className="text-foreground">{ctx.currentOrg.name}</span>
            </div>
            <div>
              <span className="uppercase tracking-widest">slug</span>{" "}
              <code className="text-foreground">{ctx.currentOrg.slug}</code>
            </div>
            <div>
              <span className="uppercase tracking-widest">id</span>{" "}
              <code className="text-foreground">{ctx.currentOrg.id}</code>
            </div>
            <div>
              <span className="uppercase tracking-widest">your role</span>{" "}
              <span className="text-foreground">{ctx.currentOrg.role}</span>
            </div>
          </CardContent>
        </Card>

        <Card className="border-destructive/40">
          <CardHeader>
            <CardTitle className="text-destructive-foreground">
              Danger zone
            </CardTitle>
            <CardDescription>
              Deleting the organization hides it from the dashboard and stops
              all of its agents from accepting new messages. This cannot be
              undone from the dashboard.
            </CardDescription>
          </CardHeader>
          <CardContent className="flex flex-col gap-3">
            <button
              type="button"
              disabled={!canDelete}
              onClick={() => setConfirmOpen(true)}
              className="self-start border border-destructive/60 bg-transparent px-3 py-1.5 text-xs text-destructive-foreground hover:bg-destructive/10 disabled:cursor-not-allowed disabled:opacity-40"
            >
              Delete organization
            </button>
            {disabledReason && (
              <p className="text-xs text-muted-foreground">
                {disabledReason}
              </p>
            )}
          </CardContent>
        </Card>
      </div>

      <ConfirmDialog
        open={confirmOpen}
        onOpenChange={handleDialogOpenChange}
        title={`Delete organization "${ctx.currentOrg.name}"?`}
        description="This soft-deletes the organization and all of its agents. Sessions on those agents will stop accepting new messages. This cannot be undone from the dashboard."
        confirmLabel="Delete"
        cancelLabel="Cancel"
        variant="destructive"
        confirming={deleting}
        onConfirm={handleConfirm}
        error={deleteError}
      />
    </div>
  );
}

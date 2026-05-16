import { useEffect, useState, type FormEvent } from "react";
import { useOutletContext } from "react-router-dom";
import { ChevronDown } from "lucide-react";

import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from "@/components/ui/card";
import { Button } from "@/components/ui/button";
import { ConfirmDialog } from "@/components/ui/confirm-dialog";
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuRadioGroup,
  DropdownMenuRadioItem,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu";
import { Input } from "@/components/ui/input";
import {
  inviteOrganizationMember,
  listOrganizationMembers,
  type OrganizationInvitation,
  type OrganizationMember,
  type OrganizationRole,
} from "@/lib/auth";
import type { AppContext } from "@/routes/AppLayout";

const ROLE_OPTIONS: OrganizationRole[] = ["member", "admin", "owner"];

function formatRole(role: OrganizationRole): string {
  return role.charAt(0).toUpperCase() + role.slice(1);
}

function formatDate(iso: string): string {
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return iso;
  return d.toLocaleDateString(undefined, {
    year: "numeric",
    month: "short",
    day: "numeric",
  });
}

export default function Settings() {
  const ctx = useOutletContext<AppContext>();
  const [confirmOpen, setConfirmOpen] = useState(false);
  const [deleting, setDeleting] = useState(false);
  const [deleteError, setDeleteError] = useState<string | null>(null);

  const [members, setMembers] = useState<OrganizationMember[] | null>(null);
  const [membersError, setMembersError] = useState<string | null>(null);
  const [inviteEmail, setInviteEmail] = useState("");
  const [inviteRole, setInviteRole] = useState<OrganizationRole>("member");
  const [inviting, setInviting] = useState(false);
  const [inviteError, setInviteError] = useState<string | null>(null);
  const [lastInvitation, setLastInvitation] =
    useState<OrganizationInvitation | null>(null);

  const isPersonal = ctx.currentOrg.is_personal;
  const isOnlyOrg = ctx.organizations.length <= 1;
  const isOwner = ctx.currentOrg.role === "owner";
  const canDelete = isOwner && !isPersonal && !isOnlyOrg;
  const disabledReason = !isOwner
    ? "Only organization owners can delete organizations."
    : isPersonal
      ? "Personal organizations can't be deleted."
      : isOnlyOrg
        ? "You can't delete your only organization."
        : null;
  const canInvite =
    ctx.currentOrg.role === "owner" || ctx.currentOrg.role === "admin";

  useEffect(() => {
    let cancelled = false;
    setMembers(null);
    setMembersError(null);
    listOrganizationMembers(ctx.currentOrg.id)
      .then((items) => {
        if (!cancelled) setMembers(items);
      })
      .catch((e) => {
        if (!cancelled) {
          setMembersError(e instanceof Error ? e.message : String(e));
        }
      });
    return () => {
      cancelled = true;
    };
  }, [ctx.currentOrg.id]);

  useEffect(() => {
    setInviteEmail("");
    setInviteRole("member");
    setInviteError(null);
    setLastInvitation(null);
  }, [ctx.currentOrg.id]);

  const handleInvite = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    const email = inviteEmail.trim();
    if (!email || !canInvite) return;
    setInviting(true);
    setInviteError(null);
    setLastInvitation(null);
    try {
      const invitation = await inviteOrganizationMember(
        ctx.currentOrg.id,
        email,
        inviteRole
      );
      setLastInvitation(invitation);
      setInviteEmail("");
    } catch (e) {
      setInviteError(e instanceof Error ? e.message : String(e));
    } finally {
      setInviting(false);
    }
  };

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

        <Card>
          <CardHeader>
            <CardTitle>Invite member</CardTitle>
            <CardDescription>
              Add a teammate to {ctx.currentOrg.name}. We’ll email them an
              invitation link; they’ll join after signing in with that address.
            </CardDescription>
          </CardHeader>
          <CardContent className="flex flex-col gap-3">
            {canInvite ? (
              <form
                onSubmit={handleInvite}
                className="flex flex-col gap-3 md:flex-row md:items-start"
              >
                <Input
                  type="email"
                  value={inviteEmail}
                  onChange={(e) => setInviteEmail(e.target.value)}
                  placeholder="teammate@example.com"
                  disabled={inviting}
                  className="max-w-sm"
                />
                <DropdownMenu>
                  <DropdownMenuTrigger asChild>
                    <Button
                      type="button"
                      variant="outline"
                      disabled={inviting}
                      aria-label="Invite role"
                      className="w-full justify-between gap-2 md:w-36"
                    >
                      <span>{formatRole(inviteRole)}</span>
                      <ChevronDown className="h-4 w-4 opacity-50" />
                    </Button>
                  </DropdownMenuTrigger>
                  <DropdownMenuContent align="start">
                    <DropdownMenuRadioGroup
                      value={inviteRole}
                      onValueChange={(value) =>
                        setInviteRole(value as OrganizationRole)
                      }
                    >
                      {ROLE_OPTIONS.map((role) => (
                        <DropdownMenuRadioItem key={role} value={role}>
                          {formatRole(role)}
                        </DropdownMenuRadioItem>
                      ))}
                    </DropdownMenuRadioGroup>
                  </DropdownMenuContent>
                </DropdownMenu>
                <Button
                  type="submit"
                  disabled={inviting || inviteEmail.trim().length === 0}
                >
                  {inviting ? "Inviting…" : "Invite"}
                </Button>
              </form>
            ) : (
              <p className="text-sm text-muted-foreground">
                Only organization owners and admins can invite members.
              </p>
            )}
            {inviteError && (
              <p className="text-xs text-destructive-foreground">
                {inviteError}
              </p>
            )}
            {lastInvitation && (
              <p className="text-xs text-brand">
                Invitation email sent to {lastInvitation.email} for the{" "}
                {formatRole(lastInvitation.role)} role.
              </p>
            )}
          </CardContent>
        </Card>

        <Card>
          <CardHeader>
            <CardTitle>Members</CardTitle>
            <CardDescription>
              People who currently have access to this organization.
            </CardDescription>
          </CardHeader>
          <CardContent>
            {membersError ? (
              <div className="border border-destructive/50 bg-destructive/10 p-3 text-sm">
                {membersError}
              </div>
            ) : members === null ? (
              <div className="text-sm text-muted-foreground">loading…</div>
            ) : members.length === 0 ? (
              <div className="text-sm text-muted-foreground">
                No members found.
              </div>
            ) : (
              <div className="overflow-hidden border border-border">
                <table className="w-full text-sm">
                  <thead className="border-b border-border bg-muted/30 text-left text-xs uppercase tracking-widest text-muted-foreground">
                    <tr>
                      <th className="px-3 py-2 font-normal">User</th>
                      <th className="px-3 py-2 font-normal">Role</th>
                      <th className="px-3 py-2 font-normal">Joined</th>
                    </tr>
                  </thead>
                  <tbody>
                    {members.map((member) => (
                      <tr
                        key={member.user_id}
                        className="border-b border-border last:border-b-0"
                      >
                        <td className="px-3 py-2">
                          <div className="font-medium text-foreground">
                            {member.display_name || member.email}
                          </div>
                          {member.display_name && (
                            <div className="text-xs text-muted-foreground">
                              {member.email}
                            </div>
                          )}
                        </td>
                        <td className="px-3 py-2 text-muted-foreground">
                          {formatRole(member.role)}
                        </td>
                        <td className="px-3 py-2 text-muted-foreground">
                          {formatDate(member.created_at)}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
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
              Delete Organization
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

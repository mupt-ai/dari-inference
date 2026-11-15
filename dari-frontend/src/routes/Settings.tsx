import { useEffect, useMemo, useState, type FormEvent } from "react";
import { Pencil } from "lucide-react";
import { useOutletContext } from "react-router-dom";

import { HelpTooltip } from "@/components/EvalFormSections";
import {
  Card,
  CardContent,
  CardHeader,
  CardTitle,
} from "@/components/ui/card";
import { LinkApps } from "@/components/LinkApps";
import { OrganizationMembersCard } from "@/components/OrganizationMembersCard";
import { Button } from "@/components/ui/button";
import { ConfirmDialog } from "@/components/ui/confirm-dialog";
import { DropdownSelect } from "@/components/ui/dropdown-select";
import { Input } from "@/components/ui/input";
import { errorMessage } from "@/lib/utils";
import {
  inviteOrganizationMember,
  type OrganizationInvitation,
  type OrganizationRole,
} from "@/lib/auth";
import {
  formatOrganizationRole,
  getInvitableOrganizationRoles,
  isOrganizationRole,
} from "@/lib/organizationRoles";
import type { AppContext } from "@/routes/AppLayout";

export default function Settings() {
  const ctx = useOutletContext<AppContext>();
  const [organizationName, setOrganizationName] = useState(ctx.currentOrg.name);
  const [editingOrganizationName, setEditingOrganizationName] = useState(false);
  const [savingOrganizationName, setSavingOrganizationName] = useState(false);
  const [organizationNameError, setOrganizationNameError] = useState<
    string | null
  >(null);
  const [confirmOpen, setConfirmOpen] = useState(false);
  const [deleting, setDeleting] = useState(false);
  const [deleteError, setDeleteError] = useState<string | null>(null);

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
  const invitableRoles = useMemo(
    () => getInvitableOrganizationRoles(ctx.currentOrg.role),
    [ctx.currentOrg.role]
  );

  useEffect(() => {
    setOrganizationName(ctx.currentOrg.name);
    setEditingOrganizationName(false);
    setOrganizationNameError(null);
    setInviteEmail("");
    setInviteRole("member");
    setInviteError(null);
    setLastInvitation(null);
  }, [ctx.currentOrg.id]);

  useEffect(() => {
    if (!invitableRoles.includes(inviteRole)) setInviteRole("member");
  }, [inviteRole, invitableRoles]);

  const handleOrganizationNameSubmit = async (
    event: FormEvent<HTMLFormElement>
  ) => {
    event.preventDefault();
    const name = organizationName.trim();
    if (!name || name === ctx.currentOrg.name || !isOwner) return;
    setSavingOrganizationName(true);
    setOrganizationNameError(null);
    try {
      await ctx.onRenameOrg(ctx.currentOrg.id, name);
      setEditingOrganizationName(false);
    } catch (e) {
      setOrganizationNameError(errorMessage(e));
    } finally {
      setSavingOrganizationName(false);
    }
  };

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
      setInviteError(errorMessage(e));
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
      setDeleteError(errorMessage(e));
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
      <h1 className="mb-6 text-xl font-medium">Settings</h1>

      <div className="flex flex-col gap-6">
        <Card>
          <CardContent className="p-0">
            {editingOrganizationName ? (
              <form
                onSubmit={handleOrganizationNameSubmit}
                className="bg-muted/20 p-4 sm:p-5"
              >
                <div className="max-w-xl">
                  <label htmlFor="organization-name" className="sr-only">
                    Organization Name
                  </label>
                  <p className="text-xs text-muted-foreground">
                    This name appears throughout the dashboard and in the
                    organization switcher.
                  </p>
                  <Input
                    id="organization-name"
                    autoFocus
                    value={organizationName}
                    onChange={(event) => setOrganizationName(event.target.value)}
                    disabled={savingOrganizationName}
                    aria-invalid={organizationNameError ? true : undefined}
                    aria-describedby={
                      organizationNameError ? "organization-name-error" : undefined
                    }
                    className="mt-3"
                  />
                  {organizationNameError ? (
                    <p
                      id="organization-name-error"
                      role="alert"
                      className="mt-2 text-xs text-destructive-foreground"
                    >
                      {organizationNameError}
                    </p>
                  ) : null}
                  <div className="mt-4 flex gap-2">
                    <Button
                      type="submit"
                      size="sm"
                      disabled={
                        savingOrganizationName ||
                        organizationName.trim().length === 0 ||
                        organizationName.trim() === ctx.currentOrg.name
                      }
                    >
                      {savingOrganizationName ? "Saving…" : "Save Changes"}
                    </Button>
                    <Button
                      type="button"
                      variant="ghost"
                      size="sm"
                      disabled={savingOrganizationName}
                      onClick={() => {
                        setOrganizationName(ctx.currentOrg.name);
                        setEditingOrganizationName(false);
                        setOrganizationNameError(null);
                      }}
                    >
                      Cancel
                    </Button>
                  </div>
                </div>
              </form>
            ) : (
              <div className="flex items-center justify-between gap-6 p-4 sm:p-5">
                <div className="min-w-0">
                  <p className="truncate text-lg font-medium text-foreground">
                    {ctx.currentOrg.name}
                  </p>
                  <p className="mt-0.5 text-xs text-muted-foreground">
                    Your Organization Name
                  </p>
                </div>
                {isOwner ? (
                  <Button
                    type="button"
                    variant="ghost"
                    size="icon"
                    className="h-8 w-8 shrink-0"
                    aria-label="Edit Organization Name"
                    title="Edit Organization Name"
                    onClick={() => setEditingOrganizationName(true)}
                  >
                    <Pencil className="h-3.5 w-3.5" aria-hidden="true" />
                  </Button>
                ) : null}
              </div>
            )}
            <dl className="divide-y divide-border border-t border-border text-xs">
              <div className="grid gap-1 px-4 py-3 sm:grid-cols-[8rem_1fr] sm:px-5">
                <dt className="text-faint">
                  Slug
                </dt>
                <dd>
                  <code className="text-foreground">{ctx.currentOrg.slug}</code>
                </dd>
              </div>
              <div className="grid gap-1 px-4 py-3 sm:grid-cols-[8rem_1fr] sm:px-5">
                <dt className="text-faint">
                  ID
                </dt>
                <dd className="min-w-0">
                  <code className="block truncate text-foreground">
                    {ctx.currentOrg.id}
                  </code>
                </dd>
              </div>
              <div className="grid gap-1 px-4 py-3 sm:grid-cols-[8rem_1fr] sm:px-5">
                <dt className="text-faint">
                  Your Role
                </dt>
                <dd className="text-foreground">
                  {formatOrganizationRole(ctx.currentOrg.role)}
                </dd>
              </div>
            </dl>
          </CardContent>
        </Card>

        <Card>
          <CardHeader>
            <CardTitle className="inline-flex items-center gap-1.5">
              Invite Member
              <HelpTooltip label="About Invite Member">
                Add a teammate to {ctx.currentOrg.name}. We’ll email them an
                invitation link; they’ll join after signing in with that address.
              </HelpTooltip>
            </CardTitle>
          </CardHeader>
          <CardContent className="flex flex-col gap-3">
            {canInvite ? (
              <form
                onSubmit={handleInvite}
                className="flex flex-col gap-3 md:flex-row md:items-start"
              >
                <label htmlFor="invite-member-email" className="sr-only">
                  Email Address
                </label>
                <Input
                  id="invite-member-email"
                  type="email"
                  value={inviteEmail}
                  onChange={(e) => setInviteEmail(e.target.value)}
                  placeholder="teammate@example.com"
                  disabled={inviting}
                  aria-invalid={inviteError ? true : undefined}
                  aria-describedby={inviteError ? "invite-member-error" : undefined}
                  className="max-w-sm"
                />
                <DropdownSelect
                  value={inviteRole}
                  onValueChange={(value) => {
                    if (isOrganizationRole(value)) setInviteRole(value);
                  }}
                  options={invitableRoles.map((role) => ({
                    value: role,
                    label: formatOrganizationRole(role),
                  }))}
                  disabled={inviting}
                  ariaLabel="Invite Role"
                  className="w-full md:w-36"
                />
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
              <p
                id="invite-member-error"
                role="alert"
                className="text-xs text-destructive-foreground"
              >
                {inviteError}
              </p>
            )}
            {lastInvitation && (
              <p className="text-xs text-brand">
                Invitation email sent to {lastInvitation.email} for the{" "}
                {formatOrganizationRole(lastInvitation.role)} role.
              </p>
            )}
          </CardContent>
        </Card>

        <OrganizationMembersCard
          organizationId={ctx.currentOrg.id}
          organizationName={ctx.currentOrg.name}
          actorUserId={ctx.user.user_id}
          actorRole={ctx.currentOrg.role}
          onCurrentUserRoleChanged={ctx.onCurrentUserRoleChanged}
        />

        <LinkApps organizationId={ctx.currentOrg.id} canManage={canInvite} />

        <Card className="border-destructive/40">
          <CardHeader>
            <CardTitle className="inline-flex items-center gap-1.5 text-destructive-foreground">
              Danger Zone
              <HelpTooltip label="About Danger Zone">
                Deleting the organization hides it from the dashboard and disables
                access to its resources. This cannot be undone from the dashboard.
              </HelpTooltip>
            </CardTitle>
          </CardHeader>
          <CardContent className="flex flex-col gap-3">
            <button
              type="button"
              disabled={!canDelete}
              onClick={() => setConfirmOpen(true)}
              className="self-start rounded-md border border-destructive/60 bg-transparent px-3 py-1.5 text-[13px] font-medium text-destructive-foreground hover:bg-destructive/10 disabled:cursor-not-allowed disabled:opacity-40"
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
        title={`Delete Organization "${ctx.currentOrg.name}"?`}
        description="This soft-deletes the organization and disables access to its resources. This cannot be undone from the dashboard."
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

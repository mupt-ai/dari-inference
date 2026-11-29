import {
  useCallback,
  useEffect,
  useLayoutEffect,
  useMemo,
  useRef,
  useState,
} from "react";

import { HelpTooltip } from "@/components/EvalFormSections";
import { OrganizationMemberRoleSelect } from "@/components/OrganizationMemberRoleSelect";
import { OrganizationMembersTable } from "@/components/OrganizationMembersTable";
import { Button } from "@/components/ui/button";
import { formatMemberName } from "@/routes/apiKeyAttribution";
import {
  Card,
  CardContent,
  CardHeader,
  CardTitle,
} from "@/components/ui/card";
import { ConfirmDialog } from "@/components/ui/confirm-dialog";
import {
  listOrganizationMembers,
  updateOrganizationMemberRole,
  type OrganizationMember,
  type OrganizationRole,
} from "@/lib/auth";
import {
  organizationMemberListErrorMessage,
  organizationRoleUpdateErrorMessage,
} from "@/lib/organizationMemberErrors";
import {
  dismissOrganizationRoleChangeErrorToast,
  showOrganizationRoleChangeErrorToast,
} from "@/lib/organizationRoleChangeToast";
import {
  formatOrganizationRole,
  getOrganizationMemberRole,
} from "@/lib/organizationRoles";

type OrganizationMembersCardProps = {
  organizationId: string;
  organizationName: string;
  actorUserId: string;
  actorRole: OrganizationRole;
  onCurrentUserRoleChanged: (
    organizationId: string,
    role: OrganizationRole
  ) => void;
};

type PendingSelfDemotion = {
  userId: string;
  nextRole: OrganizationRole;
};

type RoleChangeError = {
  userId: string;
  message: string;
};

const ROLE_CHANGE_TOAST_FOCUS_DELAY_MS = 250;

export function OrganizationMembersCard({
  organizationId,
  organizationName,
  actorUserId,
  actorRole,
  onCurrentUserRoleChanged,
}: OrganizationMembersCardProps) {
  const [members, setMembers] = useState<OrganizationMember[] | null>(null);
  const [membersError, setMembersError] = useState<string | null>(null);
  const [updatingUserIds, setUpdatingUserIds] = useState<Set<string>>(
    () => new Set()
  );
  const [roleChangeError, setRoleChangeError] =
    useState<RoleChangeError | null>(null);
  const [pendingSelfDemotion, setPendingSelfDemotion] =
    useState<PendingSelfDemotion | null>(null);
  const [dialogError, setDialogError] = useState<string | null>(null);
  const [statusMessage, setStatusMessage] = useState("");
  const activeOrganizationId = useRef<string | null>(organizationId);
  const memberListRequestGeneration = useRef(0);
  const memberListMutationGeneration = useRef(0);
  const roleChangeToastGeneration = useRef(0);

  const dismissRoleChangeError = useCallback(() => {
    roleChangeToastGeneration.current += 1;
    dismissOrganizationRoleChangeErrorToast();
    setRoleChangeError(null);
  }, []);

  useLayoutEffect(() => {
    activeOrganizationId.current = organizationId;
    return () => {
      if (activeOrganizationId.current === organizationId) {
        activeOrganizationId.current = null;
      }
    };
  }, [organizationId]);

  const loadMembers = useCallback(async (): Promise<
    OrganizationMember[] | null
  > => {
    const requestedOrganizationId = organizationId;
    const requestGeneration = ++memberListRequestGeneration.current;
    const isLatestRequest = () =>
      activeOrganizationId.current === requestedOrganizationId &&
      memberListRequestGeneration.current === requestGeneration;
    setMembersError(null);

    while (isLatestRequest()) {
      const mutationGeneration = memberListMutationGeneration.current;
      try {
        const nextMembers = await listOrganizationMembers(
          requestedOrganizationId
        );
        if (!isLatestRequest()) return null;
        if (memberListMutationGeneration.current !== mutationGeneration) {
          continue;
        }
        setMembers(nextMembers);
        const refreshedActorRole = getOrganizationMemberRole(
          nextMembers,
          actorUserId
        );
        if (refreshedActorRole) {
          onCurrentUserRoleChanged(
            requestedOrganizationId,
            refreshedActorRole
          );
        }
        return nextMembers;
      } catch (error) {
        if (isLatestRequest()) {
          setMembersError(organizationMemberListErrorMessage(error));
        }
        return null;
      }
    }
    return null;
  }, [actorUserId, onCurrentUserRoleChanged, organizationId]);

  useEffect(() => {
    setMembers(null);
    setMembersError(null);
    setUpdatingUserIds(new Set());
    dismissRoleChangeError();
    setPendingSelfDemotion(null);
    setDialogError(null);
    setStatusMessage("");
    void loadMembers();
  }, [dismissRoleChangeError, loadMembers]);

  const ownerCount = useMemo(
    () => members?.filter((member) => member.role === "owner").length ?? 0,
    [members]
  );

  const changeRole = async (
    member: OrganizationMember,
    nextRole: OrganizationRole
  ) => {
    const requestedOrganizationId = organizationId;
    setUpdatingUserIds((current) => new Set(current).add(member.user_id));
    dismissRoleChangeError();
    setDialogError(null);
    setStatusMessage("");
    try {
      const updatedMember = await updateOrganizationMemberRole(
        requestedOrganizationId,
        member.user_id,
        nextRole,
        member.role
      );
      if (activeOrganizationId.current !== requestedOrganizationId) return;
      memberListMutationGeneration.current += 1;
      setMembers((current) =>
        current?.map((item) =>
          item.user_id === updatedMember.user_id ? updatedMember : item
        ) ?? null
      );
      if (member.user_id === actorUserId) {
        onCurrentUserRoleChanged(
          requestedOrganizationId,
          updatedMember.role
        );
      }
      setPendingSelfDemotion(null);
      dismissRoleChangeError();
      setStatusMessage(
        `${formatMemberName(member)} is now ${formatOrganizationRole(updatedMember.role)}.`
      );
    } catch (error) {
      if (activeOrganizationId.current !== requestedOrganizationId) return;
      const message = organizationRoleUpdateErrorMessage(error);
      const refreshedMembers = await loadMembers();
      if (activeOrganizationId.current !== requestedOrganizationId) return;
      const refreshedRole = refreshedMembers
        ? getOrganizationMemberRole(refreshedMembers, member.user_id)
        : null;
      if (refreshedRole === nextRole) {
        setPendingSelfDemotion(null);
        setDialogError(null);
        dismissRoleChangeError();
        setStatusMessage(
          `${formatMemberName(member)} is now ${formatOrganizationRole(nextRole)}.`
        );
      } else if (member.user_id === actorUserId) {
        setDialogError(message);
      } else {
        const toastGeneration = ++roleChangeToastGeneration.current;
        setRoleChangeError({
          userId: member.user_id,
          message,
        });
        showOrganizationRoleChangeErrorToast({
          memberLabel: formatMemberName(member),
          message,
          onAutoClose: () => {
            if (roleChangeToastGeneration.current !== toastGeneration) return;
            setRoleChangeError((current) =>
              current?.userId === member.user_id ? null : current
            );
          },
          onDismiss: () => {
            if (roleChangeToastGeneration.current !== toastGeneration) return;
            setRoleChangeError((current) =>
              current?.userId === member.user_id ? null : current
            );
            window.setTimeout(() => {
              if (roleChangeToastGeneration.current !== toastGeneration) return;
              const returnFocusTarget =
                document.getElementById(
                  `organization-member-role-${member.user_id}`
                ) ?? document.getElementById("organization-member-search");
              returnFocusTarget?.focus({ preventScroll: true });
            }, ROLE_CHANGE_TOAST_FOCUS_DELAY_MS);
          },
        });
      }
    } finally {
      if (activeOrganizationId.current === requestedOrganizationId) {
        setUpdatingUserIds((current) => {
          const next = new Set(current);
          next.delete(member.user_id);
          return next;
        });
      }
    }
  };

  const handleRoleChange = (
    member: OrganizationMember,
    nextRole: OrganizationRole
  ) => {
    if (nextRole === member.role || updatingUserIds.has(member.user_id)) return;
    if (member.user_id === actorUserId) {
      setDialogError(null);
      setPendingSelfDemotion({ userId: member.user_id, nextRole });
      return;
    }
    void changeRole(member, nextRole);
  };

  const handleDialogOpenChange = (open: boolean) => {
    const pendingUserId = pendingSelfDemotion?.userId;
    if (!open && (!pendingUserId || !updatingUserIds.has(pendingUserId))) {
      setPendingSelfDemotion(null);
      setDialogError(null);
    }
  };

  const pendingMember = pendingSelfDemotion
    ? members?.find(
        (member) => member.user_id === pendingSelfDemotion.userId
      ) ?? null
    : null;
  const pendingRole = pendingSelfDemotion?.nextRole;

  return (
    <>
      <Card>
        <CardHeader>
          <CardTitle className="inline-flex items-center gap-1.5">
            Members
            <HelpTooltip label="About Members">
              People who currently have access to this organization.
            </HelpTooltip>
          </CardTitle>
        </CardHeader>
        <CardContent>
          <p className="sr-only" aria-live="polite">
            {statusMessage}
          </p>
          {membersError ? (
            <div
              role="alert"
              className="flex flex-col items-start gap-3 rounded-md border border-destructive/50 bg-destructive/10 p-3 text-sm"
            >
              <span>{membersError}</span>
              <Button type="button" variant="outline" size="sm" onClick={loadMembers}>
                Retry
              </Button>
            </div>
          ) : members === null ? (
            <div className="text-sm text-muted-foreground">Loading…</div>
          ) : members.length === 0 ? (
            <div className="text-sm text-muted-foreground">
              No members found.
            </div>
          ) : (
            <OrganizationMembersTable
              key={organizationId}
              members={members}
              actorUserId={actorUserId}
              renderRoleCell={(member) => {
                const roleControlId = `organization-member-role-${member.user_id}`;
                const memberRoleError =
                  roleChangeError?.userId === member.user_id
                    ? roleChangeError.message
                    : null;
                const errorId = memberRoleError
                  ? `member-role-error-${member.user_id}`
                  : undefined;
                return (
                  <>
                    <OrganizationMemberRoleSelect
                      id={roleControlId}
                      actorUserId={actorUserId}
                      actorRole={actorRole}
                      member={member}
                      ownerCount={ownerCount}
                      disabled={updatingUserIds.has(member.user_id)}
                      updating={updatingUserIds.has(member.user_id)}
                      describedBy={errorId}
                      onRoleChange={(role) =>
                        handleRoleChange(member, role)
                      }
                    />
                    {memberRoleError ? (
                      <span id={errorId} className="sr-only">
                        {memberRoleError}
                      </span>
                    ) : null}
                  </>
                );
              }}
            />
          )}
        </CardContent>
      </Card>

      <ConfirmDialog
        open={pendingSelfDemotion !== null}
        onOpenChange={handleDialogOpenChange}
        title="Change Your Role?"
        description={
          pendingMember && pendingRole
            ? `You’ll change from ${formatOrganizationRole(pendingMember.role)} to ${formatOrganizationRole(pendingRole)} in ${organizationName} and immediately lose the permissions that come with your current role.`
            : undefined
        }
        confirmLabel="Change Role"
        cancelLabel="Cancel"
        confirming={
          pendingMember
            ? updatingUserIds.has(pendingMember.user_id)
            : false
        }
        onConfirm={() => {
          if (pendingMember && pendingRole) {
            void changeRole(pendingMember, pendingRole);
          }
        }}
        error={dialogError}
      />
    </>
  );
}

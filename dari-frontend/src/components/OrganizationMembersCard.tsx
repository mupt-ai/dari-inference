import {
  useCallback,
  useEffect,
  useLayoutEffect,
  useMemo,
  useRef,
  useState,
} from "react";

import { OrganizationMemberRoleSelect } from "@/components/OrganizationMemberRoleSelect";
import { Button } from "@/components/ui/button";
import {
  Card,
  CardContent,
  CardDescription,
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
import { formatOrganizationRole } from "@/lib/organizationRoles";
import { errorMessage, formatDate } from "@/lib/utils";

type OrganizationMembersCardProps = {
  organizationId: string;
  organizationName: string;
  actorUserId: string;
  actorRole: OrganizationRole;
  onCurrentUserRoleChanged: (role: OrganizationRole) => void;
};

type PendingSelfDemotion = {
  userId: string;
  nextRole: OrganizationRole;
};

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
  const [roleErrors, setRoleErrors] = useState<Record<string, string>>({});
  const [pendingSelfDemotion, setPendingSelfDemotion] =
    useState<PendingSelfDemotion | null>(null);
  const [dialogError, setDialogError] = useState<string | null>(null);
  const [statusMessage, setStatusMessage] = useState("");
  const activeOrganizationId = useRef<string | null>(organizationId);

  useLayoutEffect(() => {
    activeOrganizationId.current = organizationId;
    return () => {
      if (activeOrganizationId.current === organizationId) {
        activeOrganizationId.current = null;
      }
    };
  }, [organizationId]);

  const loadMembers = useCallback(async () => {
    const requestedOrganizationId = organizationId;
    setMembersError(null);
    try {
      const nextMembers = await listOrganizationMembers(requestedOrganizationId);
      if (activeOrganizationId.current === requestedOrganizationId) {
        setMembers(nextMembers);
      }
    } catch (error) {
      if (activeOrganizationId.current === requestedOrganizationId) {
        setMembersError(errorMessage(error));
      }
    }
  }, [organizationId]);

  useEffect(() => {
    let cancelled = false;
    setMembers(null);
    setMembersError(null);
    setUpdatingUserIds(new Set());
    setRoleErrors({});
    setPendingSelfDemotion(null);
    setDialogError(null);
    setStatusMessage("");
    listOrganizationMembers(organizationId)
      .then((nextMembers) => {
        if (!cancelled) setMembers(nextMembers);
      })
      .catch((error) => {
        if (!cancelled) setMembersError(errorMessage(error));
      });
    return () => {
      cancelled = true;
    };
  }, [organizationId]);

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
    setRoleErrors((current) => {
      const next = { ...current };
      delete next[member.user_id];
      return next;
    });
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
      setMembers((current) =>
        current?.map((item) =>
          item.user_id === updatedMember.user_id ? updatedMember : item
        ) ?? null
      );
      if (member.user_id === actorUserId) {
        onCurrentUserRoleChanged(updatedMember.role);
      }
      setPendingSelfDemotion(null);
      setStatusMessage(
        `${member.display_name || member.email} is now ${formatOrganizationRole(updatedMember.role)}.`
      );
    } catch (error) {
      if (activeOrganizationId.current !== requestedOrganizationId) return;
      const message = errorMessage(error);
      if (member.user_id === actorUserId) {
        setDialogError(message);
      } else {
        setRoleErrors((current) => ({
          ...current,
          [member.user_id]: message,
        }));
      }
      await loadMembers();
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
          <CardTitle>Members</CardTitle>
          <CardDescription>
            People who currently have access to this organization.
          </CardDescription>
        </CardHeader>
        <CardContent>
          <p className="sr-only" aria-live="polite">
            {statusMessage}
          </p>
          {membersError ? (
            <div
              role="alert"
              className="flex flex-col items-start gap-3 border border-destructive/50 bg-destructive/10 p-3 text-sm"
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
            <div className="overflow-x-auto border border-border">
              <table className="w-full min-w-[36rem] text-sm">
                <thead className="border-b border-border bg-muted/30 text-left text-xs uppercase tracking-widest text-muted-foreground">
                  <tr>
                    <th scope="col" className="px-3 py-2 font-normal">
                      User
                    </th>
                    <th scope="col" className="px-3 py-2 font-normal">
                      Role
                    </th>
                    <th
                      scope="col"
                      className="whitespace-nowrap px-3 py-2 font-normal"
                    >
                      Joined
                    </th>
                  </tr>
                </thead>
                <tbody>
                  {members.map((member) => {
                    const memberRoleError = roleErrors[member.user_id];
                    const errorId = memberRoleError
                      ? `member-role-error-${member.user_id}`
                      : undefined;
                    return (
                      <tr
                        key={member.user_id}
                        className="border-b border-border last:border-b-0"
                      >
                        <td className="px-3 py-2">
                          <div className="font-medium text-foreground">
                            {member.display_name || member.email}
                            {member.user_id === actorUserId ? (
                              <span className="ml-1 font-normal text-muted-foreground">
                                (You)
                              </span>
                            ) : null}
                          </div>
                          {member.display_name ? (
                            <div className="text-xs text-muted-foreground">
                              {member.email}
                            </div>
                          ) : null}
                        </td>
                        <td className="px-3 py-2 text-muted-foreground">
                          <OrganizationMemberRoleSelect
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
                            <p
                              id={errorId}
                              role="alert"
                              className="mt-1 max-w-64 text-xs text-destructive-foreground"
                            >
                              {memberRoleError}
                            </p>
                          ) : null}
                        </td>
                        <td className="whitespace-nowrap px-3 py-2 tabular-nums text-muted-foreground">
                          {formatDate(member.created_at)}
                        </td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>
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

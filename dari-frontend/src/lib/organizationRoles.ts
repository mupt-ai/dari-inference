import type {
  OrganizationMember,
  OrganizationRole,
} from "@/lib/auth";

export const ORGANIZATION_ROLES: readonly OrganizationRole[] = [
  "member",
  "admin",
  "owner",
];

export type OrganizationRoleOption = {
  role: OrganizationRole;
  disabled: boolean;
};

export type OrganizationRoleChangePolicy = {
  options: OrganizationRoleOption[];
  helperText: string | null;
};

export function formatOrganizationRole(role: OrganizationRole): string {
  return role.charAt(0).toUpperCase() + role.slice(1);
}

export function getOrganizationMemberRole(
  members: readonly OrganizationMember[],
  userId: string
): OrganizationRole | null {
  return members.find((member) => member.user_id === userId)?.role ?? null;
}

/** All of Activity. A member sees only their own agent sessions. */
export function canViewOrganizationActivity(role: OrganizationRole): boolean {
  return role === "owner" || role === "admin";
}

export function getInvitableOrganizationRoles(
  actorRole: OrganizationRole
): readonly OrganizationRole[] {
  if (actorRole === "owner") return ORGANIZATION_ROLES;
  if (actorRole === "admin") {
    return ORGANIZATION_ROLES.filter((role) => role !== "owner");
  }
  return [];
}

export function getOrganizationRoleChangePolicy({
  actorUserId,
  actorRole,
  member,
  ownerCount,
}: {
  actorUserId: string;
  actorRole: OrganizationRole;
  member: OrganizationMember;
  ownerCount: number;
}): OrganizationRoleChangePolicy | null {
  if (actorRole === "owner") {
    const helperText = getProtectedOwnerMessage(member, ownerCount);
    return {
      options: ORGANIZATION_ROLES.map((role) => ({
        role,
        disabled: helperText !== null && role !== "owner",
      })),
      helperText,
    };
  }
  const adminCanPromoteMember =
    actorRole === "admin" && member.role === "member";
  const adminCanDemoteSelf =
    actorRole === "admin" &&
    actorUserId === member.user_id &&
    member.role === "admin";
  if (!adminCanPromoteMember && !adminCanDemoteSelf) return null;
  return {
    options: ORGANIZATION_ROLES.filter((role) => role !== "owner").map(
      (role) => ({ role, disabled: false })
    ),
    helperText: null,
  };
}

export function isOrganizationRole(value: string): value is OrganizationRole {
  return ORGANIZATION_ROLES.some((role) => role === value);
}

function getProtectedOwnerMessage(
  member: OrganizationMember,
  ownerCount: number
): string | null {
  if (member.is_personal_owner) {
    return "The personal organization owner’s role can’t be changed.";
  }
  if (member.role === "owner" && ownerCount <= 1) {
    return "Assign the Owner role to someone else before changing this role.";
  }
  return null;
}

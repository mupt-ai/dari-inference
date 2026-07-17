import { expect, test } from "bun:test";

import type { OrganizationMember } from "../src/lib/auth";
import {
  getInvitableOrganizationRoles,
  getOrganizationMemberRole,
  getOrganizationRoleChangePolicy,
} from "../src/lib/organizationRoles";

const member: OrganizationMember = {
  user_id: "usr_member",
  email: "member@example.test",
  display_name: "Member",
  role: "member",
  created_at: "2026-07-15T00:00:00Z",
  is_personal_owner: false,
};

test("lets owners assign every role", () => {
  const policy = getOrganizationRoleChangePolicy({
    actorUserId: "usr_owner",
    actorRole: "owner",
    member,
    ownerCount: 1,
  });

  expect(policy?.options).toEqual([
    { role: "member", disabled: false },
    { role: "admin", disabled: false },
    { role: "owner", disabled: false },
  ]);
  expect(policy?.helperText).toBeNull();
});

test("explains why the last owner and personal owner cannot be demoted", () => {
  const lastOwnerPolicy = getOrganizationRoleChangePolicy({
    actorUserId: "usr_owner",
    actorRole: "owner",
    member: { ...member, user_id: "usr_owner", role: "owner" },
    ownerCount: 1,
  });
  const personalOwnerPolicy = getOrganizationRoleChangePolicy({
    actorUserId: "usr_owner",
    actorRole: "owner",
    member: {
      ...member,
      user_id: "usr_owner",
      role: "owner",
      is_personal_owner: true,
    },
    ownerCount: 2,
  });

  expect(lastOwnerPolicy?.options).toEqual([
    { role: "member", disabled: true },
    { role: "admin", disabled: true },
    { role: "owner", disabled: false },
  ]);
  expect(lastOwnerPolicy?.helperText).toContain("Assign the Owner role");
  expect(personalOwnerPolicy?.helperText).toContain("personal organization");
});

test("limits admins to member promotions and their own demotion", () => {
  const memberPolicy = getOrganizationRoleChangePolicy({
    actorUserId: "usr_admin",
    actorRole: "admin",
    member,
    ownerCount: 1,
  });
  const ownPolicy = getOrganizationRoleChangePolicy({
    actorUserId: "usr_admin",
    actorRole: "admin",
    member: { ...member, user_id: "usr_admin", role: "admin" },
    ownerCount: 1,
  });
  const otherAdminPolicy = getOrganizationRoleChangePolicy({
    actorUserId: "usr_admin",
    actorRole: "admin",
    member: { ...member, role: "admin" },
    ownerCount: 1,
  });

  const expectedOptions = [
    { role: "member", disabled: false },
    { role: "admin", disabled: false },
  ];
  expect(memberPolicy?.options).toEqual(expectedOptions);
  expect(ownPolicy?.options).toEqual(expectedOptions);
  expect(otherAdminPolicy).toBeNull();
});

test("does not expose role controls to members", () => {
  expect(
    getOrganizationRoleChangePolicy({
      actorUserId: "usr_member",
      actorRole: "member",
      member,
      ownerCount: 1,
    }),
  ).toBeNull();
});

test("allows admins to invite members and admins but not owners", () => {
  expect(getInvitableOrganizationRoles("admin")).toEqual(["member", "admin"]);
  expect(getInvitableOrganizationRoles("owner")).toEqual([
    "member",
    "admin",
    "owner",
  ]);
  expect(getInvitableOrganizationRoles("member")).toEqual([]);
});

test("reads authoritative roles from refreshed member snapshots", () => {
  const refreshedMembers = [
    { ...member, user_id: "usr_owner", role: "admin" as const },
    member,
  ];

  expect(getOrganizationMemberRole(refreshedMembers, "usr_owner")).toBe(
    "admin",
  );
  expect(
    getOrganizationMemberRole(refreshedMembers, "usr_platform_admin"),
  ).toBeNull();
});

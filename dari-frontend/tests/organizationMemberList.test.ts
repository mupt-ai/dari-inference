import { expect, test } from "bun:test";

import type { OrganizationMember } from "../src/lib/auth";
import {
  DEFAULT_ORGANIZATION_MEMBER_SORT,
  filterAndSortOrganizationMembers,
  nextOrganizationMemberSort,
  paginateOrganizationMembers,
  type OrganizationMemberSort,
} from "../src/lib/organizationMemberList";

const members: OrganizationMember[] = [
  member("usr_zoe", "Zoe Zebra", "zoe@example.test", "member", "2026-03-03"),
  member("usr_alice", "Alice Archer", "alice@example.test", "admin", "2026-01-01"),
  member("usr_owner", "Olivia Owner", "owner@example.test", "owner", "2026-02-02"),
  member("usr_email", null, "bravo@example.test", "member", "2026-04-04"),
];

test("searches member names and emails without case sensitivity", () => {
  expect(
    filterAndSortOrganizationMembers(
      members,
      "  ALICE  ",
      DEFAULT_ORGANIZATION_MEMBER_SORT
    ).map((item) => item.user_id)
  ).toEqual(["usr_alice"]);
  expect(
    filterAndSortOrganizationMembers(
      members,
      "BRAVO@EXAMPLE",
      DEFAULT_ORGANIZATION_MEMBER_SORT
    ).map((item) => item.user_id)
  ).toEqual(["usr_email"]);
});

test("sorts display names by first name and falls back to email", () => {
  expect(
    filterAndSortOrganizationMembers(
      members,
      "",
      DEFAULT_ORGANIZATION_MEMBER_SORT
    ).map((item) => item.user_id)
  ).toEqual(["usr_alice", "usr_email", "usr_owner", "usr_zoe"]);

  expect(
    filterAndSortOrganizationMembers(members, "", {
      column: "name",
      direction: "desc",
    }).map((item) => item.user_id)
  ).toEqual(["usr_zoe", "usr_owner", "usr_email", "usr_alice"]);
});

test("sorts roles owner, admin, member and reverses the hierarchy", () => {
  const ascending: OrganizationMemberSort = {
    column: "role",
    direction: "asc",
  };
  expect(
    filterAndSortOrganizationMembers(members, "", ascending).map(
      (item) => item.role
    )
  ).toEqual(["owner", "admin", "member", "member"]);
  expect(
    filterAndSortOrganizationMembers(members, "", {
      ...ascending,
      direction: "desc",
    }).map((item) => item.role)
  ).toEqual(["member", "member", "admin", "owner"]);
});

test("uses newest first when Joined is selected, then toggles direction", () => {
  const newestFirst = nextOrganizationMemberSort(
    DEFAULT_ORGANIZATION_MEMBER_SORT,
    "joined"
  );
  expect(newestFirst).toEqual({ column: "joined", direction: "desc" });
  expect(
    filterAndSortOrganizationMembers(members, "", newestFirst).map(
      (item) => item.user_id
    )
  ).toEqual(["usr_email", "usr_zoe", "usr_owner", "usr_alice"]);
  expect(nextOrganizationMemberSort(newestFirst, "joined")).toEqual({
    column: "joined",
    direction: "asc",
  });
});

test("paginates at 20 members and clamps pages to the available range", () => {
  const manyMembers = Array.from({ length: 45 }, (_, index) =>
    member(
      `usr_${index + 1}`,
      `Member ${index + 1}`,
      `member-${index + 1}@example.test`,
      "member",
      "2026-01-01"
    )
  );

  expect(paginateOrganizationMembers(manyMembers, 1)).toMatchObject({
    page: 1,
    pageCount: 3,
    rangeStart: 1,
    rangeEnd: 20,
  });
  expect(paginateOrganizationMembers(manyMembers, 1).items).toHaveLength(20);
  expect(paginateOrganizationMembers(manyMembers, 99)).toMatchObject({
    page: 3,
    pageCount: 3,
    rangeStart: 41,
    rangeEnd: 45,
  });
  expect(paginateOrganizationMembers(manyMembers, 99).items).toHaveLength(5);
});

function member(
  userId: string,
  displayName: string | null,
  email: string,
  role: OrganizationMember["role"],
  createdAt: string
): OrganizationMember {
  return {
    user_id: userId,
    display_name: displayName,
    email,
    role,
    created_at: `${createdAt}T00:00:00Z`,
    is_personal_owner: false,
  };
}

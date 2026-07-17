import { expect, test } from "bun:test";

import {
  organizationMemberListErrorMessage,
  organizationRoleUpdateErrorMessage,
} from "../src/lib/organizationMemberErrors";

test("replaces organization member API details with public-safe messages", () => {
  const internalDetail =
    "User 'usr_internal' cannot change member 'usr_target' in 'org_internal'.";

  expect(
    organizationRoleUpdateErrorMessage(apiError(403, internalDetail))
  ).toBe("You don't have permission to change this member's role.");
  expect(
    organizationRoleUpdateErrorMessage(apiError(404, internalDetail))
  ).toBe("This organization or member is no longer available.");
  expect(
    organizationMemberListErrorMessage(apiError(403, internalDetail))
  ).toBe("You don't have permission to view this organization's members.");
});

test("does not display unexpected error details", () => {
  const internalDetail = "database host internal.example.test";

  expect(organizationRoleUpdateErrorMessage(new Error(internalDetail))).toBe(
    "We couldn't change this member's role. Check your connection and try again."
  );
  expect(organizationMemberListErrorMessage(new Error(internalDetail))).toBe(
    "We couldn't load organization members. Check your connection and try again."
  );
});

function apiError(status: number, detail: string): Error {
  return Object.assign(new Error(detail), { status });
}

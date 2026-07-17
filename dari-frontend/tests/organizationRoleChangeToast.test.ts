import { expect, mock, test } from "bun:test";

const errorCalls: Array<[unknown, Record<string, unknown>]> = [];
const dismissCalls: unknown[] = [];

mock.module("sonner", () => ({
  toast: {
    error: (title: unknown, options: Record<string, unknown>) => {
      errorCalls.push([title, options]);
      return options.id;
    },
    dismiss: (id: unknown) => {
      dismissCalls.push(id);
      return id;
    },
  },
}));

test("shows a timed, public-safe role change toast", async () => {
  const { showOrganizationRoleChangeErrorToast } = await import(
    "../src/lib/organizationRoleChangeToast"
  );
  const onAutoClose = () => {};
  const onDismiss = () => {};

  showOrganizationRoleChangeErrorToast({
    memberLabel: "Docker Admin",
    message: "You don't have permission to change this member's role.",
    onAutoClose,
    onDismiss,
  });

  expect(errorCalls).toHaveLength(1);
  expect(errorCalls[0]?.[0]).toBe("Role Change Failed");
  expect(errorCalls[0]?.[1]).toMatchObject({
    id: "organization-role-change-error",
    description:
      "Couldn’t change the role for Docker Admin. You don't have permission to change this member's role.",
    duration: 5_000,
    closeButton: true,
    onAutoClose,
    onDismiss,
  });
});

test("dismisses the current role change toast by its stable id", async () => {
  const { dismissOrganizationRoleChangeErrorToast } = await import(
    "../src/lib/organizationRoleChangeToast"
  );

  dismissOrganizationRoleChangeErrorToast();

  expect(dismissCalls).toEqual(["organization-role-change-error"]);
});

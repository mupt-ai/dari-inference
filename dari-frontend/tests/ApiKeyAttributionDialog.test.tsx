import { afterEach, expect, mock, test } from "bun:test";
import { cleanup, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import type { ButtonHTMLAttributes, InputHTMLAttributes } from "react";

import type { OrganizationApiKey, OrganizationMember } from "../src/lib/auth";
import {
  formatApiKeyAttribution,
  formatMemberName,
} from "../src/routes/apiKeyAttribution";

mock.module("@/components/ui/button", () => ({
  Button: (props: ButtonHTMLAttributes<HTMLButtonElement>) => <button {...props} />,
}));

mock.module("@/components/ui/dialog-classes", () => ({
  DIALOG_CONTENT_CLASS: "dialog-content",
  DIALOG_OVERLAY_CLASS: "dialog-overlay",
}));

mock.module("@/components/ui/input", () => ({
  Input: (props: InputHTMLAttributes<HTMLInputElement>) => <input {...props} />,
}));

mock.module("@/lib/utils", () => ({
  cn: (...values: Array<string | false | null | undefined>) =>
    values.filter(Boolean).join(" "),
}));

mock.module("@/routes/apiKeyAttribution", () => ({
  formatApiKeyAttribution,
  formatMemberName,
}));

afterEach(cleanup);

const MEMBERS: OrganizationMember[] = [
  {
    user_id: "usr_alice",
    email: "alice@example.test",
    display_name: "Alice Example",
    role: "member",
    created_at: "2026-07-15T00:00:00Z",
  },
  {
    user_id: "usr_bob",
    email: "bob@example.test",
    display_name: "Bob Example",
    role: "admin",
    created_at: "2026-07-15T00:00:00Z",
  },
];

function apiKey(attributedUserId: string | null = null): OrganizationApiKey {
  return {
    id: "key_1",
    label: "Support Router",
    key_prefix: "dari_example",
    key_kind: "manual",
    key_type: "routing",
    created_by_user_id: "usr_owner",
    created_for_user_id: null,
    attributed_to_user_id: attributedUserId,
    device_name: null,
    created_at: "2026-07-15T00:00:00Z",
    last_used_at: null,
    expires_at: null,
    revoked_at: null,
  };
}

test("filters teammates and saves the selected assignment", async () => {
  const { ApiKeyAttributionDialog } = await import(
    "../src/routes/ApiKeyAttributionDialog"
  );
  const onSave = mock((_userId: string | null) => undefined);
  const user = userEvent.setup();

  render(
    <ApiKeyAttributionDialog
      apiKey={apiKey()}
      members={MEMBERS}
      saving={false}
      error={null}
      onOpenChange={() => undefined}
      onSave={onSave}
    />
  );

  await user.type(screen.getByPlaceholderText("Search Teammates"), "alice");
  expect(screen.getByRole("radio", { name: /Alice Example/ })).toBeDefined();
  expect(screen.queryByRole("radio", { name: /Bob Example/ })).toBeNull();

  await user.click(screen.getByRole("radio", { name: /Alice Example/ }));
  await user.click(screen.getByRole("button", { name: "Save Assignment" }));
  expect(onSave).toHaveBeenCalledWith("usr_alice");
});

test("clears an existing assignment", async () => {
  const { ApiKeyAttributionDialog } = await import(
    "../src/routes/ApiKeyAttributionDialog"
  );
  const onSave = mock((_userId: string | null) => undefined);
  const user = userEvent.setup();

  render(
    <ApiKeyAttributionDialog
      apiKey={apiKey("usr_alice")}
      members={MEMBERS}
      saving={false}
      error={null}
      onOpenChange={() => undefined}
      onSave={onSave}
    />
  );

  await user.click(screen.getByRole("button", { name: "Clear Assignment" }));
  await user.click(screen.getByRole("button", { name: "Save Assignment" }));
  expect(onSave).toHaveBeenCalledWith(null);
});

test("does not expose an internal user ID when membership data is unavailable", () => {
  expect(
    formatApiKeyAttribution("usr_missing", { status: "ready", members: MEMBERS })
  ).toBe("Unavailable");
  expect(formatApiKeyAttribution("usr_missing", { status: "failed" })).toBe(
    "Unavailable"
  );
});

import { expect, mock, test } from "bun:test";
import React, { type ButtonHTMLAttributes, type InputHTMLAttributes } from "react";
import { renderToStaticMarkup } from "react-dom/server";

import type {
  OrganizationCredential,
  RouterModelGroup,
} from "../src/lib/auth";

mock.module("@/components/ui/button", () => ({
  Button: (props: ButtonHTMLAttributes<HTMLButtonElement>) => <button {...props} />,
}));
mock.module("@/components/ui/confirm-dialog", () => ({
  ConfirmDialog: () => null,
}));
mock.module("@/components/ui/dialog-classes", () => ({
  DIALOG_CONTENT_CLASS: "",
  DIALOG_OVERLAY_CLASS: "",
}));
mock.module("@/components/ui/dropdown-select", () => ({
  DropdownSelect: () => null,
}));
mock.module("@/components/ui/input", () => ({
  Input: (props: InputHTMLAttributes<HTMLInputElement>) => <input {...props} />,
}));

const utils = await import("../src/lib/utils");
mock.module("@/lib/auth", () => ({
  completeSubscriptionOAuth: () => undefined,
  createProviderCredential: () => undefined,
  deleteProviderCredential: () => undefined,
  startSubscriptionOAuth: () => undefined,
  updateProviderCredential: () => undefined,
}));
mock.module("@/lib/utils", () => utils);

const { ProviderCredentials, providerOptions } = await import(
  "../src/components/ProviderCredentials"
);

const customCredential: OrganizationCredential = {
  id: "cred_acme",
  name: "PROVIDER_ACME_123",
  label: "Acme Production",
  provider: "acme",
  auth_scheme: "api_key",
  safe_metadata: {},
  payload_version: 1,
  credential_kind: "secret",
  credential_scope: "organization",
  owner_user_id: null,
  oauth_provider: null,
  created_by_user_id: "usr_owner",
  updated_by_user_id: "usr_owner",
  created_at: "2026-08-26T00:00:00Z",
  updated_at: "2026-08-26T00:00:00Z",
  last_used_at: null,
  deleted_at: null,
};

const groups: RouterModelGroup[] = [
  {
    provider: "baseten",
    provider_label: "Baseten",
    models: [],
  },
];

test("merges built-in, catalog, and saved custom providers", () => {
  const options = providerOptions(groups, [customCredential]);
  expect(options).toContainEqual({ value: "openrouter", label: "OpenRouter" });
  expect(options).toContainEqual({
    value: "amazon-bedrock",
    label: "Amazon Bedrock",
  });
  expect(options).toContainEqual({ value: "baseten", label: "Baseten" });
  expect(options).toContainEqual({ value: "acme", label: "Acme" });
});

test("renders a provider credential ledger with one add action", () => {
  const markup = renderToStaticMarkup(
    <ProviderCredentials
      organizationId="org_123"
      credentials={[customCredential]}
      modelGroups={groups}
      disabled={false}
      onChanged={() => undefined}
    />,
  );

  expect(markup).toContain("Saved Provider Credentials");
  expect(markup).toContain("Acme Production");
  expect(markup).toContain("Acme");
  expect(markup).toContain("API Key");
  expect(markup).toContain("Last Used");
  expect(markup).toContain("Never");
  expect(markup).toContain("Add Credential");
  expect(markup.match(/Add Credential/g)).toHaveLength(1);
  expect(markup).not.toContain("Not Configured");
});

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
mock.module("@/components/EvalFormSections", () => ({
  HelpTooltip: ({ children }: { children: React.ReactNode }) => <>{children}</>,
}));
mock.module("@/components/ui/input", () => ({
  Input: (props: InputHTMLAttributes<HTMLInputElement>) => <input {...props} />,
}));
mock.module("@/components/ui/checkbox", () => ({
  Checkbox: (props: InputHTMLAttributes<HTMLInputElement>) => (
    <input type="checkbox" {...props} />
  ),
}));

const utils = await import("../src/lib/utils");
mock.module("@/lib/auth", () => ({
  completeSubscriptionOAuth: () => undefined,
  createProviderCredential: () => undefined,
  deleteProviderCredential: () => undefined,
  listCredentials: () => undefined,
  markCredentialAvailable: () => undefined,
  renameSubscription: () => undefined,
  setSubscriptionAutoReset: () => undefined,
  startSubscriptionOAuth: () => undefined,
  updateProviderCredential: () => undefined,
}));
mock.module("@/lib/utils", () => utils);

const { ProviderCredentials, assumeRoleTrustPolicy, providerOptions } =
  await import("../src/components/ProviderCredentials");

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

const roleCredential: OrganizationCredential = {
  ...customCredential,
  id: "cred_bedrock_role",
  name: "PROVIDER_AMAZON_BEDROCK_456",
  label: "Bedrock Role",
  provider: "amazon-bedrock",
  auth_scheme: "aws_assume_role",
  safe_metadata: {
    region: "us-east-1",
    role_arn: "arn:aws:iam::123456789012:role/dari-bedrock",
    external_id: "org_123",
  },
};

const azureCredential: OrganizationCredential = {
  ...customCredential,
  id: "cred_azure",
  name: "PROVIDER_AZURE_789",
  label: "Azure Production",
  provider: "azure",
  auth_scheme: "azure_api_key",
  safe_metadata: { endpoint: "https://dari.services.ai.azure.com" },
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
    value: "vercel-ai-gateway",
    label: "Vercel AI Gateway",
  });
  expect(options).toContainEqual({
    value: "amazon-bedrock",
    label: "Amazon Bedrock",
  });
  expect(options).toContainEqual({ value: "azure", label: "Microsoft Azure" });
  expect(options).toContainEqual({ value: "google", label: "Google" });
  expect(options).toContainEqual({ value: "baseten", label: "Baseten" });
  expect(options).toContainEqual({ value: "acme", label: "Acme" });
});

test("renders a provider credential ledger with one add action", () => {
  const markup = renderToStaticMarkup(
    <ProviderCredentials
      organizationId="org_123"
      credentials={[customCredential, roleCredential, azureCredential]}
      modelGroups={groups}
      awsAssumeRole={null}
      disabled={false}
      onChanged={() => undefined}
    />,
  );

  expect(markup).toContain("Saved Provider Credentials");
  expect(markup).toContain("Acme Production");
  expect(markup).toContain("Acme");
  expect(markup).toContain("API Key");
  expect(markup).toContain("Bedrock Role");
  expect(markup).toContain("AWS Role");
  expect(markup).toContain("arn:aws:iam::123456789012:role/dari-bedrock");
  expect(markup).toContain("Azure Production");
  expect(markup).toContain("Microsoft Azure");
  // The endpoint is edit-only; the ledger keeps the Method column short.
  expect(markup).not.toContain("https://dari.services.ai.azure.com");
  expect(markup).toContain("Last Used");
  expect(markup).toContain("Never");
  expect(markup).toContain("Add Credential");
  expect(markup.match(/Add Credential/g)).toHaveLength(1);
  expect(markup).not.toContain("Not Configured");
});

test("renders the trust policy a customer role must carry", () => {
  const policy = JSON.parse(
    assumeRoleTrustPolicy({
      principal_arn: "arn:aws:iam::210987654321:role/dari-routing",
      external_id: "org_123",
    }),
  );
  expect(policy.Statement).toEqual([
    {
      Effect: "Allow",
      Principal: { AWS: "arn:aws:iam::210987654321:role/dari-routing" },
      Action: "sts:AssumeRole",
      Condition: { StringEquals: { "sts:ExternalId": "org_123" } },
    },
  ]);
});

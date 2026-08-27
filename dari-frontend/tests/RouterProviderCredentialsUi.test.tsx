import { expect, mock, test } from "bun:test";
import React, {
  type ButtonHTMLAttributes,
  type HTMLAttributes,
  type InputHTMLAttributes,
} from "react";
import { renderToStaticMarkup } from "react-dom/server";

import type { RouterModelGroup } from "../src/lib/auth";

mock.module("@/components/ui/button", () => ({
  Button: (props: ButtonHTMLAttributes<HTMLButtonElement>) => <button {...props} />,
}));

mock.module("@/components/ui/dialog-classes", () => ({
  DIALOG_CONTENT_CLASS: "",
  DIALOG_OVERLAY_CLASS: "",
}));

mock.module("@/components/ui/dropdown-select", () => ({
  DropdownSelect: ({ ariaLabel }: { ariaLabel: string }) => (
    <button type="button" aria-label={ariaLabel} />
  ),
}));

mock.module("@/components/ui/input", () => ({
  Input: (props: InputHTMLAttributes<HTMLInputElement>) => <input {...props} />,
}));

// Pass the real module through — a partial mock leaks into other test
// files via Bun's global module registry and breaks their imports.
const actualUtils = await import("../src/lib/utils");
mock.module("@/lib/utils", () => actualUtils);

const actualCredentialHelpers = await import("../src/lib/routerProviderCredentials");
mock.module("@/lib/routerProviderCredentials", () => actualCredentialHelpers);

const actualRouterModels = await import("../src/routes/routerModels");
mock.module("@/routes/routerModels", () => actualRouterModels);

mock.module("@radix-ui/react-dialog", () => ({
  // Honor `open` — this mock leaks into other test files via Bun's global
  // module registry, where dialogs render closed.
  Root: ({ open, children }: { open?: boolean; children: React.ReactNode }) =>
    open === false ? null : <>{children}</>,
  Portal: ({ children }: { children: React.ReactNode }) => <>{children}</>,
  Overlay: (props: HTMLAttributes<HTMLDivElement>) => <div {...props} />,
  Content: ({ children, ...props }: HTMLAttributes<HTMLDivElement>) => (
    <div role="dialog" {...props}>{children}</div>
  ),
  Title: (props: HTMLAttributes<HTMLHeadingElement>) => <h2 {...props} />,
  Description: (props: HTMLAttributes<HTMLParagraphElement>) => <p {...props} />,
  Close: ({ children }: { children: React.ReactNode }) => <>{children}</>,
}));

const {
  ProviderCredentialDialog,
  RouterProviderCredentials,
} = await import("../src/components/RouterProviderCredentials");
const { providerCredentialDraftError } = actualCredentialHelpers;

const modelGroups: RouterModelGroup[] = [
  {
    provider: "amazon-bedrock",
    provider_label: "Amazon Bedrock",
    models: [
      {
        id: "anthropic/claude-sonnet-4-6",
        provider: "amazon-bedrock",
        display_name: "Claude Sonnet 4.6",
        cost: { input: 1, output: 2 },
        supported_thinking_levels: ["high"],
        supports_managed_key: false,
      },
    ],
  },
];

const sharedProps = {
  provider: "amazon-bedrock",
  providerLabel: "Amazon Bedrock",
  apiKey: "",
  awsAuth: {
    type: "aws_sigv4" as const,
    access_key_id: "",
    secret_access_key: "",
    session_token: "",
    region: "us-east-1",
  },
  disabled: false,
  onApiKeyChange: () => undefined,
  onAwsAuthChange: () => undefined,
  onApply: () => undefined,
  onOpenChange: () => undefined,
};

const providerProps = {
  modelGroups,
  selectedModels: ["anthropic/claude-sonnet-4-6"],
  providers: ["amazon-bedrock"],
  credentials: [],
  credentialsError: null,
  providerKeys: {},
  providerCredentialIds: {},
  providerAwsAuth: {
    "amazon-bedrock": sharedProps.awsAuth,
  },
  onProviderAwsAuthChange: () => undefined,
  onProviderKeyChange: () => undefined,
  onProviderCredentialChange: () => undefined,
  onProviderKeyModeChange: () => undefined,
};

test("validates new and stored credential drafts without changing payload rules", () => {
  expect(
    providerCredentialDraftError({
      mode: "new",
      apiKey: "",
      awsAuth: sharedProps.awsAuth,
      hasStoredSecret: false,
    }),
  ).toBe("Enter an API key.");
  expect(
    providerCredentialDraftError({
      mode: "new",
      apiKey: "",
      awsAuth: sharedProps.awsAuth,
      hasStoredSecret: true,
    }),
  ).toBeNull();
  expect(
    providerCredentialDraftError({
      mode: "aws_sigv4",
      apiKey: "",
      awsAuth: sharedProps.awsAuth,
      hasStoredSecret: true,
    }),
  ).toBeNull();
  expect(
    providerCredentialDraftError({
      mode: "aws_sigv4",
      apiKey: "",
      awsAuth: { ...sharedProps.awsAuth, access_key_id: "replacement" },
      hasStoredSecret: true,
    }),
  ).toBe(
    "Enter both the access key ID and secret access key to replace AWS credentials.",
  );
  expect(
    providerCredentialDraftError({
      mode: "aws_sigv4",
      apiKey: "",
      awsAuth: { ...sharedProps.awsAuth, region: "" },
      hasStoredSecret: false,
    }),
  ).toBe("Enter the AWS region used for Bedrock requests.");
});

test("keeps a configured Bedrock API key out of the inline provider row", () => {
  const markup = renderToStaticMarkup(
    <RouterProviderCredentials
      {...providerProps}
      providerKeyModes={{ "amazon-bedrock": "new" }}
      configuredDirectKeyProviders={["amazon-bedrock"]}
    />,
  );

  expect(markup).toContain("Amazon Bedrock");
  expect(markup).toContain(">Saved Key<");
  expect(markup).toContain(">API Key<");
  expect(markup).toContain(">AWS IAM<");
  expect(markup).toContain("Key Set");
  expect(markup).not.toContain("Configure");
  expect(markup).toContain('aria-haspopup="dialog"');
  expect(markup).not.toContain('type="password"');
});

test("summarizes configured AWS IAM authentication without rendering secrets", () => {
  const markup = renderToStaticMarkup(
    <RouterProviderCredentials
      {...providerProps}
      providerKeyModes={{ "amazon-bedrock": "aws_sigv4" }}
      configuredAwsAuthProviders={["amazon-bedrock"]}
    />,
  );

  expect(markup).toContain("AWS IAM · us-east-1");
  expect(markup).not.toContain("Configure");
  expect(markup).not.toContain('type="password"');
});

test("renders an accessible API key dialog with hidden input and retention copy", () => {
  const markup = renderToStaticMarkup(
    <ProviderCredentialDialog
      {...sharedProps}
      mode="new"
      hasStoredSecret
    />,
  );

  expect(markup).toContain('role="dialog"');
  expect(markup).toContain("Amazon Bedrock API Key");
  expect(markup).toContain('type="password"');
  expect(markup).toContain('autoComplete="new-password"');
  expect(markup).toContain('placeholder="Unchanged"');
  expect(markup).toContain("Stored key is hidden. Leave blank to keep it.");
  expect(markup).toContain('aria-label="Close Credential Dialog"');
  expect(markup).not.toContain(">Cancel<");
  expect(markup).toContain(">Apply<");
});

test("renders all AWS IAM fields with temporary-credential guidance", () => {
  const markup = renderToStaticMarkup(
    <ProviderCredentialDialog
      {...sharedProps}
      mode="aws_sigv4"
      hasStoredSecret
    />,
  );

  expect(markup).toContain("Amazon Bedrock AWS IAM Credentials");
  expect(markup).toContain("Access Key ID");
  expect(markup).toContain("Secret Access Key");
  expect(markup).toContain("Session Token");
  expect(markup).toContain("AWS Region");
  expect(markup).toContain("Stored values are hidden");
  expect(markup).toContain("Optional");
  expect(markup).toContain('value="us-east-1"');
  expect((markup.match(/type="password"/g) ?? []).length).toBe(3);
});

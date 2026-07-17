import { expect, mock, test } from "bun:test";
import type { ButtonHTMLAttributes, HTMLAttributes } from "react";
import { renderToStaticMarkup } from "react-dom/server";

mock.module("@/components/ui/button", () => ({
  Button: ({
    variant: _variant,
    size: _size,
    ...props
  }: ButtonHTMLAttributes<HTMLButtonElement> & {
    variant?: string;
    size?: string;
  }) => <button {...props} />,
}));

mock.module("@/components/ui/card", () => ({
  Card: (props: HTMLAttributes<HTMLDivElement>) => <div {...props} />,
}));

test("renders an accessible, dismissible role change alert", async () => {
  const { OrganizationRoleChangeErrorAlert } = await import(
    "../src/components/OrganizationRoleChangeErrorAlert"
  );
  const html = renderToStaticMarkup(
    <OrganizationRoleChangeErrorAlert
      memberLabel="Docker Admin"
      message="You don't have permission to change this member's role."
      onDismiss={() => {}}
    />
  );

  expect(html).toContain('role="alert"');
  expect(html).toContain('aria-atomic="true"');
  expect(html).toContain("Role Change Failed");
  expect(html).toContain("Docker Admin");
  expect(html).toContain('aria-label="Dismiss Role Change Error"');
});

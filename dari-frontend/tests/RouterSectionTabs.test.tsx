import { expect, mock, test } from "bun:test";
import { renderToStaticMarkup } from "react-dom/server";
import { StaticRouter } from "react-router-dom/server";

mock.module("@/lib/utils", () => ({
  cn: (...values: unknown[]) => values.filter(Boolean).join(" "),
  errorMessage: (error: unknown) => String(error),
}));

const { RouterSectionTabs } = await import(
  "../src/components/RouterSectionTabs"
);
type RouterSection = Parameters<typeof RouterSectionTabs>[0]["activeSection"];

function renderTabs(activeSection: RouterSection): string {
  return renderToStaticMarkup(
    <StaticRouter location="/routers">
      <RouterSectionTabs activeSection={activeSection} />
    </StaticRouter>,
  );
}

function linkMarkup(html: string, label: string): string {
  return html.match(new RegExp(`<a[^>]*>${label}</a>`))?.[0] ?? "";
}

test("marks Your Routers as the default active section", () => {
  const html = renderTabs("routers");

  expect(linkMarkup(html, "Your Routers")).toContain('aria-current="page"');
  expect(linkMarkup(html, "Templates")).not.toContain('aria-current="page"');
  expect(html).toContain('href="/routers/templates"');
});

test("marks Templates as the active catalog section", () => {
  const html = renderTabs("templates");

  expect(linkMarkup(html, "Templates")).toContain('aria-current="page"');
  expect(linkMarkup(html, "Your Routers")).not.toContain('aria-current="page"');
});

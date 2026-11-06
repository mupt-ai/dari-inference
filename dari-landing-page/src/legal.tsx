import { useEffect } from "react";

import { SiteFooter, SiteHeader } from "./home/Chrome";
import { Markdown } from "./markdown";
import privacyPolicy from "./legal/privacy.md?raw";
import termsOfService from "./legal/terms.md?raw";

function LegalPage({
  title,
  updated,
  content,
}: {
  title: string;
  updated: string;
  content: string;
}) {
  useEffect(() => {
    document.title = `${title} — dari.dev`;
  }, [title]);

  return (
    <main className="linear-page min-h-screen bg-background text-foreground">
      <SiteHeader />
      <article className="linear-blog-article">
        <a href="/" className="linear-blog-back">
          ← Back To Home
        </a>
        <h1>{title}</h1>
        <p className="linear-blog-byline">Last updated {updated}</p>
        <div className="linear-blog-content">
          <Markdown>{content}</Markdown>
        </div>
      </article>
      <SiteFooter />
    </main>
  );
}

export function PrivacyPolicyPage() {
  return (
    <LegalPage
      title="Privacy Policy"
      updated="November 5, 2026"
      content={privacyPolicy}
    />
  );
}

export function TermsOfServicePage() {
  return (
    <LegalPage
      title="Terms of Service"
      updated="November 5, 2026"
      content={termsOfService}
    />
  );
}

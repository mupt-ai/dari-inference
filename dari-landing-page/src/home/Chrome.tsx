import "./home.css";

/*
 * The site's header and footer, shared by the home page and the pages it links to. Each carries
 * the home page's colours itself (the dc class), so it looks the same on any page. Off the home
 * page the header drops the line that runs down into the home page's headline band, and both get
 * a rule between them and the page.
 */

const LINKS = {
  app: "https://app.dari.dev/login",
  docs: "https://docs.dari.dev",
  github: "https://github.com/mupt-ai/dari-router",
  x: "https://x.com/daridotdev",
  selfbench: "https://selfbench.dev",
};

export function SiteHeader({ home = false }: { home?: boolean }) {
  return (
    <header className="dc dc-top" data-plain={!home || undefined}>
      <a href="/" className="dc-brand">
        <img src="/landing/logo-mark.svg" width={24} height={24} alt="" />
        dari.dev
      </a>
      <nav>
        <a className="dc-nav-docs" href={LINKS.docs}>
          Docs
        </a>
        <a href="/pricing">Pricing</a>
        <a className="dc-nav-cta" href={LINKS.app}>
          Get Started
        </a>
      </nav>
    </header>
  );
}

/** The copyright and the links. The home page puts them beside Start Routing; other pages, in SiteFooter. */
export function FooterLinks() {
  return (
    <>
      <span>© 2026 dari.dev</span>
      <nav>
        <a href="/blog">Blog</a>
        <a href="/privacy">Privacy</a>
        <a href="/terms">Terms</a>
        <a href={LINKS.selfbench}>self-bench</a>
        <a href={LINKS.github}>GitHub</a>
        <a href={LINKS.x}>X</a>
      </nav>
    </>
  );
}

export function SiteFooter({ home = false }: { home?: boolean }) {
  return (
    <footer className="dc dc-foot" data-plain={!home || undefined}>
      <FooterLinks />
    </footer>
  );
}

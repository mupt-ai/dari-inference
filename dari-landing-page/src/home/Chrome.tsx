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
        <span className="dc-nav-links">
          <a className="dc-nav-docs" href={LINKS.docs}>
            Docs
          </a>
          <a href="/pricing">Pricing</a>
          <a className="dc-nav-blog" href="/blog">
            Blog
          </a>
        </span>
        <span className="dc-nav-start">
          <a className="dc-nav-cta" href={LINKS.app}>
            Get Started
            {/* Traced once around the edge each time the home page sends a request down its line. */}
            <svg className="dc-cta-ring" aria-hidden="true">
              <rect x={0.5} y={0.5} rx={6} pathLength={100} />
            </svg>
          </a>
        </span>
      </nav>
    </header>
  );
}

export function SiteFooter({ home = false }: { home?: boolean }) {
  return (
    <footer className="dc dc-foot" data-plain={!home || undefined}>
      <span>© 2026 dari.dev</span>
      <nav>
        <a href="/blog">Blog</a>
        <a href={LINKS.selfbench}>self-bench</a>
        <a href={LINKS.github}>GitHub</a>
        <a href={LINKS.x}>X</a>
      </nav>
    </footer>
  );
}

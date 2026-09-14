const appHref = "https://app.dari.dev/login";
const docsHref = "https://docs.dari.dev";
const demoHref = "https://calendly.com/avyay-dari/30min";

export function Logo({ footer = false }: { footer?: boolean }) {
  return (
    <a href="/" className="brand-lockup" aria-label="dari.dev Home">
      <img src="/landing/logo-mark.svg" alt="" className={footer ? "h-11 w-11" : "h-8 w-8"} />
      <span>dari.dev</span>
    </a>
  );
}

export function Nav() {
  const onPricing = window.location.pathname.replace(/\/+$/, "") === "/pricing";

  return (
    <header className="site-nav">
      <nav className="page-shell nav-inner" aria-label="Main Navigation">
        <Logo />
        <div className="nav-links">
          <a href={docsHref} target="_blank" rel="noreferrer">Docs</a>
          <a href="/pricing" aria-current={onPricing ? "page" : undefined}>Pricing</a>
          <a className="nav-action nav-call" href={demoHref}>Book A Call</a>
          <a className="nav-action nav-cta" href={appHref}>Get Started</a>
        </div>
      </nav>
    </header>
  );
}

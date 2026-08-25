import type { AnchorHTMLAttributes, ReactNode } from "react";

export const DEMO_HREF = "https://calendly.com/avyay-dari/30min";
export const DEV_SITE_HREF = "https://dari.dev";

export function Brand({
  className = "",
  href = "/",
  label = "Dari Home",
}: {
  className?: string;
  href?: string;
  label?: string;
}) {
  return (
    <a className={`dari-brand ${className}`} href={href} aria-label={label}>
      <img src="/landing/logo-mark.svg" alt="" />
      <span>Dari</span>
    </a>
  );
}

export function DemoLink({
  children = "Book A Call",
  className = "",
  ...props
}: Omit<AnchorHTMLAttributes<HTMLAnchorElement>, "href"> & {
  children?: ReactNode;
}) {
  return (
    <a
      {...props}
      className={`demo-link ${className}`}
      href={DEMO_HREF}
      target="_blank"
      rel="noreferrer"
    >
      <span>{children}</span>
      <svg viewBox="0 0 16 16" aria-hidden="true">
        <path d="M3 8h9M8.5 3.5 13 8l-4.5 4.5" />
      </svg>
    </a>
  );
}

export function SiteFooter({ className = "" }: { className?: string }) {
  return (
    <footer className={`site-footer ${className}`}>
      <div className="site-footer-main">
        <div className="site-footer-brand">
          <Brand className="site-footer-logo" href={DEV_SITE_HREF} label="Dari.dev" />
          <p>Efficient model routing, bounded by your quality bar.</p>
        </div>
        <div className="site-footer-links">
          <a href={DEV_SITE_HREF} target="_blank" rel="noreferrer">dari.dev</a>
          <a href={DEMO_HREF} target="_blank" rel="noreferrer">Book A Call</a>
        </div>
      </div>
      <div className="site-footer-bottom">© 2026 Mupt, Inc. All rights reserved.</div>
    </footer>
  );
}

export const usd = (value: number, fractionDigits = 0) =>
  value.toLocaleString("en-US", {
    style: "currency",
    currency: "USD",
    minimumFractionDigits: fractionDigits,
    maximumFractionDigits: fractionDigits,
  });

import { useEffect } from "react";

import { LinkButton, Reveal } from "./components/LandingPrimitives";
import { SiteFooter, SiteHeader } from "./home/Chrome";

const demoHref = "https://calendly.com/avyay-dari/30min";
const appHref = "https://app.dari.dev/login";

// The same tiers, prices, and wording as the app's plans (app.dari.dev/usage).
const plans = [
  {
    id: "gateway",
    name: "Gateway",
    price: "$0",
    per: "/mo",
    summary: "Pool your Claude and Codex subscriptions, fall back to your own API keys, or use Dari Managed Billing.",
    features: ["Personal Subscriptions", "Managed Billing", "Your Provider Keys", "No Autorouting"],
    cta: { label: "Get Started", href: appHref, external: false },
    featured: false,
  },
  {
    id: "autorouting",
    name: "Autorouting",
    price: "$20",
    per: "/mo for individuals",
    summary: "The auto-router picks a model and thinking level for every request.",
    features: ["Everything In Gateway", "Unlimited Routing In Your Agents", "Auto Router API At 1¢ Per Decision"],
    cta: { label: "Start Routing", href: appHref, external: false },
    featured: true,
  },
  {
    id: "teams",
    name: "Teams And Enterprise",
    price: "Custom",
    per: null,
    summary: "Plans for teams, private routing, and dedicated support.",
    features: ["Private Router", "Volume Pricing", "Dedicated Support"],
    cta: { label: "Contact Us", href: demoHref, external: true },
    featured: false,
  },
] as const;

function PlanCard({ plan }: { plan: (typeof plans)[number] }) {
  return (
    <article className={`plan-card ${plan.featured ? "featured" : ""}`} aria-labelledby={`plan-${plan.id}`}>
      <h3 id={`plan-${plan.id}`} className="plan-name">{plan.name}</h3>
      <p className="plan-price">
        <strong>{plan.price}</strong>
        {plan.per ? <span>{plan.per}</span> : null}
      </p>
      <p className="plan-summary">{plan.summary}</p>
      <ul className="plan-features">
        {plan.features.map((feature) => (
          <li key={feature}>{feature}</li>
        ))}
      </ul>
      <div className="plan-cta">
        <LinkButton
          href={plan.cta.href}
          variant={plan.featured ? "primary" : "outline"}
          fullWidth
          {...(plan.cta.external ? { target: "_blank", rel: "noreferrer" } : {})}
        >
          {plan.cta.label}
        </LinkButton>
      </div>
    </article>
  );
}

export function PricingPage() {
  useEffect(() => {
    document.title = "Pricing — dari.dev";
  }, []);

  return (
    <main className="linear-page">
      <SiteHeader />
      <section className="linear-pricing-plans" aria-labelledby="pricing-heading">
        <div className="page-shell">
          <Reveal>
            <h1 id="pricing-heading" className="visually-hidden">Pricing</h1>
            <div className="plan-grid">
              {plans.map((plan) => (
                <PlanCard key={plan.id} plan={plan} />
              ))}
            </div>
          </Reveal>
        </div>
      </section>
      <SiteFooter />
    </main>
  );
}

import { useEffect } from "react";

import { LinkButton, Reveal } from "./components/LandingPrimitives";
import { SiteFooter, SiteHeader } from "./home/Chrome";

const demoHref = "https://calendly.com/avyay-dari/30min";
const appHref = "https://app.dari.dev/login";
const docsHref = "https://docs.dari.dev";

function CTA() {
  return (
    <section className="cta-section page-shell">
      <Reveal>
        <p className="eyebrow">Get Started</p>
        <h2>Route Your Agents Through dari.dev.</h2>
        <p>Connect your workload, choose your models, and start routing requests.</p>
        <div className="hero-actions centered">
          <LinkButton href={appHref} variant="primary">Get Started</LinkButton>
          <LinkButton href={demoHref} target="_blank" rel="noreferrer">Book a Call</LinkButton>
        </div>
      </Reveal>
    </section>
  );
}

// The same tiers, prices, and wording as the app's plans (app.dari.dev/usage).
const plans = [
  {
    id: "gateway",
    name: "Gateway",
    price: "$0",
    per: "/mo",
    summary: "Use your AI subscriptions, Dari managed billing, or your own provider keys on routers with one model.",
    features: ["Personal Subscriptions", "Managed Billing", "Your Provider Keys", "No Autorouting"],
    cta: { label: "Get Started", href: appHref, external: false },
    featured: false,
  },
  {
    id: "autorouting",
    name: "Autorouting",
    price: "$20",
    per: "/mo for individuals",
    summary: "The dari/routing router picks a model and thinking level for every request.",
    features: ["Everything In Gateway", "Routers With Many Models", "Flat Monthly Price"],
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

const billingModes = [
  { label: "Gateway", detail: "Use personal subscriptions, Dari managed billing, or your own provider keys. Managed usage is billed as you use it; there is no monthly Gateway fee." },
  { label: "Autorouting", detail: "$20 per month for individuals unlocks the dari/routing router, which chooses a model for each request." },
  { label: "Teams And Enterprise", detail: "Contact us for team plans, private routing, and dedicated support." },
] as const;

const faqs = [
  {
    q: "What Is Included In Gateway?",
    a: "Gateway lets you connect personal AI subscriptions, use Dari managed billing, and bring your own provider keys. It does not include autorouting.",
  },
  {
    q: "What Does Autorouting Cost?",
    a: "$20 per month for individuals. Autorouting unlocks the dari/routing router, which chooses a model for each request.",
  },
  {
    q: "Does Gateway Have A Monthly Fee?",
    a: "No. Gateway has no monthly fee; managed usage is billed as you use it.",
  },
  {
    q: "Do Teams And Enterprise Have The Same Pricing?",
    a: "Contact us to discuss plans for teams and enterprise.",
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
      <section className="linear-pricing-hero page-shell">
        <Reveal>
          <p className="eyebrow">Pricing</p>
          <h1>Gateway Or Autorouting.</h1>
          <p className="linear-pricing-intro">
            Gateway gives you subscriptions, managed billing, and BYOK. Autorouting unlocks the dari/routing router for $20 per month for individuals.
          </p>
        </Reveal>
      </section>

      <section className="linear-pricing-plans" aria-labelledby="plans-heading">
        <div className="page-shell">
          <Reveal>
            <h2 id="plans-heading" className="visually-hidden">Plans</h2>
            <div className="plan-grid">
              {plans.map((plan) => (
                <PlanCard key={plan.id} plan={plan} />
              ))}
            </div>
          </Reveal>
        </div>
      </section>

      <section className="linear-pricing-billing" aria-labelledby="billing-heading">
        <div className="page-shell">
          <Reveal>
            <div className="billing-statement">
              <p className="eyebrow">Two Ways To Route</p>
              <p className="billing-figure">Gateway</p>
              <h2 id="billing-heading">Or Autorouting.</h2>
              <p className="section-lead">Gateway gives you subscriptions, Dari managed billing, and your own provider keys. Autorouting adds the dari/routing router for $20 per month for individuals.</p>
            </div>
          </Reveal>
          <div className="billing-modes">
            {billingModes.map((mode, index) => (
              <Reveal key={mode.label} delay={70 + index * 55}>
                <div className="billing-mode">
                  <h3>{mode.label}</h3>
                  <p>{mode.detail}</p>
                </div>
              </Reveal>
            ))}
          </div>
        </div>
      </section>

      <section className="linear-pricing-enterprise" aria-labelledby="enterprise-heading">
        <div className="page-shell enterprise-grid">
          <Reveal>
            <div>
              <p className="eyebrow">Enterprise</p>
              <h2 id="enterprise-heading">Train a Router on Your Workload.</h2>
              <p className="section-lead">Our SLM router is trained on coding-agent traces. If your traffic looks different, enterprise teams can train a private one on their own workload and evals.</p>
              <div className="hero-actions">
                <LinkButton href={demoHref} target="_blank" rel="noreferrer">Talk To Us</LinkButton>
              </div>
            </div>
          </Reveal>
        </div>
      </section>

      <section className="linear-pricing-faq" aria-labelledby="faq-heading">
        <div className="page-shell faq-grid">
          <Reveal>
            <div>
              <p className="eyebrow">Questions</p>
              <h2 id="faq-heading">Before You Route.</h2>
              <p className="section-lead">What gets billed, what does not, and how provider keys change the answer.</p>
              <a className="text-link" href={docsHref} target="_blank" rel="noreferrer">Read the Docs <span aria-hidden="true">→</span></a>
            </div>
          </Reveal>
          <Reveal delay={70}>
            <div className="faq-list">
              {faqs.map((faq) => (
                <details key={faq.q}>
                  <summary>
                    <span>{faq.q}</span>
                    <i aria-hidden="true" />
                  </summary>
                  <p>{faq.a}</p>
                </details>
              ))}
            </div>
          </Reveal>
        </div>
      </section>

      <CTA />
      <SiteFooter />
    </main>
  );
}

import { useEffect, useState, type KeyboardEvent, type ReactNode } from "react";

import { LinkButton, Reveal } from "./components/LandingPrimitives";

const demoHref = "https://calendly.com/avyay-dari/30min";
const appHref = "https://app.dari.dev/login";
const docsHref = "https://docs.dari.dev";

const tasks = [
  { id: "triage", label: "Triage Support", bar: 43, note: "Fast classification and extraction" },
  { id: "research", label: "Synthesize Research", bar: 61, note: "Multi-source reasoning with citations" },
  { id: "review", label: "Review a Code Change", bar: 76, note: "Repository-aware technical judgment" },
  { id: "migration", label: "Plan a Migration", bar: 86, note: "High-stakes, multi-step planning" },
] as const;

const costTiers = [1, 2, 3, 4, 5] as const;

const models = [
  { name: "Model S", quality: 32, tier: 1 },
  { name: "Model M", quality: 52, tier: 2 },
  { name: "Model L", quality: 69, tier: 3 },
  { name: "Model XL", quality: 81, tier: 4 },
  { name: "Model Reasoning", quality: 93, tier: 5 },
] as const;

const costLabel = (tier: number) => "$".repeat(tier);
// Inset the tier band so the top row's label has headroom inside the plot.
const tierOffset = (tier: number) =>
  `${5 + ((tier - 1) / (costTiers.length - 1)) * 72}%`;

function cheapestModelClearing(bar: number) {
  const clearing = models.filter((model) => model.quality >= bar);
  const candidates = clearing.length > 0 ? clearing : models;
  return candidates.reduce((best, model) => (model.tier < best.tier ? model : best));
}

function Logo({ footer = false }: { footer?: boolean }) {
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
          <a className="nav-cta" href={appHref}>Get Started</a>
        </div>
      </nav>
    </header>
  );
}

function QualityMap() {
  const [taskId, setTaskId] = useState<(typeof tasks)[number]["id"]>("review");
  const task = tasks.find((item) => item.id === taskId) ?? tasks[0];
  const selected = cheapestModelClearing(task.bar);
  const plotSummary = `Cost rises up the chart and quality rises to the right. ${selected.name} is the cheapest model good enough for this task.`;

  return (
    <div className="quality-demo">
      <div className="task-picker" aria-label="Choose a task">
        <span className="picker-label">Try a Task</span>
        <div className="task-options">
          {tasks.map((item) => (
            <button
              key={item.id}
              type="button"
              className={item.id === task.id ? "active" : ""}
              aria-pressed={item.id === task.id}
              onClick={() => setTaskId(item.id)}
            >
              {item.label}
            </button>
          ))}
        </div>
      </div>

      <figure className="quality-figure" aria-labelledby="quality-caption">
        <div className="figure-heading">
          <div>
            <p>{task.label}</p>
            <span>{task.note}</span>
          </div>
          <span className="estimate-label">Illustrative Estimates</span>
        </div>
        <div className="quality-plot" aria-label={plotSummary}>
          <span className="plot-cost-label">Cost</span>
          <div className="plot-cost-axis" aria-hidden="true">
            {costTiers.map((tier) => (
              <span key={tier} style={{ bottom: tierOffset(tier) }}>{costLabel(tier)}</span>
            ))}
          </div>
          <div className="plot-area">
            {costTiers.map((tier) => (
              <span key={tier} className="plot-gridline" style={{ bottom: tierOffset(tier) }} aria-hidden="true" />
            ))}
            <div className="plot-cleared" style={{ left: `${task.bar}%` }} aria-hidden="true" />
            <div className="threshold" style={{ left: `${task.bar}%` }}>
              <span>Quality This Task Needs</span>
            </div>
            {models.map((model) => {
              const isSelected = model.name === selected.name;
              return (
                <div
                  key={model.name}
                  className={`model-point ${isSelected ? "selected" : ""}`}
                  style={{ left: `${model.quality}%`, bottom: tierOffset(model.tier) }}
                >
                  <span className="point-label">
                    <strong>{model.name}</strong>
                  </span>
                  <span className="point-dot" />
                </div>
              );
            })}
          </div>
          <span className="plot-x-start">Lower Quality</span>
          <span className="plot-x-end">Higher Quality</span>
        </div>
        <div className="quality-mobile-axis" aria-label={plotSummary}>
          <div className="quality-mobile-threshold">
            <span>Quality This Task Needs</span>
            <i aria-hidden="true" />
          </div>
          <div className="quality-mobile-models">
            {models.map((model) => {
              const isSelected = model.name === selected.name;
              return (
                <div key={model.name} className={`quality-mobile-model ${isSelected ? "selected" : ""}`}>
                  <div className="quality-mobile-model-heading">
                    <strong>{model.name}</strong>
                    <span>{costLabel(model.tier)}</span>
                  </div>
                  <div className="quality-mobile-track" aria-hidden="true">
                    <span style={{ width: `${model.quality}%` }} />
                    <i style={{ left: `${task.bar}%` }} />
                  </div>
                  {isSelected ? <em>dari.dev Selects</em> : null}
                </div>
              );
            })}
          </div>
          <div className="quality-mobile-axis-labels" aria-hidden="true">
            <span>Lower Quality</span>
            <span>Higher Quality</span>
          </div>
        </div>
        <figcaption id="quality-caption">
          dari.dev selects <strong>{selected.name}</strong>: of the models good enough for this task, it sits lowest on the cost axis. <span>Illustrative estimates—not a performance or savings guarantee.</span>
        </figcaption>
      </figure>
    </div>
  );
}

function HeroBackdrop() {
  return (
    <div className="hero-backdrop" aria-hidden="true">
      <svg viewBox="0 0 1200 360" preserveAspectRatio="xMidYMid slice">
        <defs>
          <linearGradient id="current-fade" x1="0" x2="1">
            <stop offset="0" stopColor="#8ee6bd" stopOpacity="0" />
            <stop offset=".18" stopColor="#8ee6bd" stopOpacity=".34" />
            <stop offset=".72" stopColor="#8ee6bd" stopOpacity=".58" />
            <stop offset="1" stopColor="#8ee6bd" stopOpacity="0" />
          </linearGradient>
          <filter id="current-glow" x="-40%" y="-300%" width="180%" height="700%">
            <feGaussianBlur stdDeviation="4" />
          </filter>
        </defs>

        <g className="token-guides">
          <path d="M-20 62 H510 C650 62 675 174 800 174" />
          <path d="M-20 108 H520 C650 108 680 176 800 176" />
          <path d="M-20 152 H545 C650 152 690 178 800 178" />
          <path d="M-20 208 H545 C650 208 690 182 800 182" />
          <path d="M-20 252 H520 C650 252 680 184 800 184" />
          <path d="M-20 298 H510 C650 298 675 186 800 186" />
        </g>

        <g className="token-streams">
          <path className="token-stream token-stream-a" d="M-20 62 H510 C650 62 675 174 800 174" />
          <path className="token-stream token-stream-b" d="M-20 108 H520 C650 108 680 176 800 176" />
          <path className="token-stream token-stream-c" d="M-20 152 H545 C650 152 690 178 800 178" />
          <path className="token-stream token-stream-d" d="M-20 208 H545 C650 208 690 182 800 182" />
          <path className="token-stream token-stream-e" d="M-20 252 H520 C650 252 680 184 800 184" />
          <path className="token-stream token-stream-f" d="M-20 298 H510 C650 298 675 186 800 186" />
        </g>

        <g className="output-current-group">
          <path className="output-glow" d="M770 180 H1220" />
          <path className="output-stream" d="M770 180 H1220" />
          <circle className="merge-point" cx="785" cy="180" r="3" />
        </g>
      </svg>
    </div>
  );
}

function Hero() {
  return (
    <section className="hero page-shell">
      <HeroBackdrop />
      <div className="hero-content">
      <Reveal>
        <p className="eyebrow">The Model Router for AI Agents</p>
        <h1>Run More Agents. Spend the Same.</h1>
        <p className="hero-copy">
          That’s the routing goal: send suitable work to lower-cost models and reserve frontier models for the hard requests, all within the quality bar and policies you set.
        </p>
        <div className="hero-actions">
          <LinkButton href={appHref} variant="primary">Start Routing</LinkButton>
          <LinkButton href={demoHref} target="_blank" rel="noreferrer">Book a Call</LinkButton>
        </div>
      </Reveal>
      <Reveal delay={80}><QualityMap /></Reveal>
      </div>
    </section>
  );
}

const benchmarkResults = [
  { value: "2.6×", claim: "Cheaper", detail: "Than the lowest-cost comparison run on the full suite." },
  { value: "4.7%", claim: "Higher Accuracy", detail: "Than that lower-performing, higher-cost comparison run." },
  { value: "7×", claim: "Cheaper", detail: "Than Fable 5 + Claude Code, within roughly four accuracy points." },
] as const;

function Evidence() {
  return (
    <section className="section page-shell" id="benchmarks">
      <Reveal>
        <div className="evidence-heading">
          <p className="eyebrow">Measured, Not Assumed</p>
          <h2>More Agent Work For The Same Budget.</h2>
          <p className="section-lead">Results from dari.dev Router with the mini-SWE harness on the full 89-task Terminal-Bench 2.1 suite.</p>
        </div>
      </Reveal>
      <div className="benchmark-results">
        {benchmarkResults.map((result, index) => (
          <Reveal key={result.value} delay={index * 55}>
            <article className="benchmark-result">
              <strong>{result.value}</strong>
              <h3>{result.claim}</h3>
              <p>{result.detail}</p>
            </article>
          </Reveal>
        ))}
      </div>
      <Reveal delay={170}>
        <p className="benchmark-note">Comparisons are calculated from the published Terminal-Bench 2.1 runs shown in our methodology. Cost ratios are rounded.</p>
        <a className="text-link" href="/blog/auto-routing-models">Read the Benchmark Methodology <span aria-hidden="true">→</span></a>
      </Reveal>
    </section>
  );
}

const agentInstallations = {
  "Claude Code": {
    label: "Anthropic Messages",
    file: "claude-code.sh",
    description: "Set the endpoint once, then keep using Claude Code and its subagents.",
    code: `export DARI_ROUTING_API_KEY="dari_..."

ANTHROPIC_BASE_URL="https://routing.dari.dev" \\
ANTHROPIC_AUTH_TOKEN="$DARI_ROUTING_API_KEY" \\
ANTHROPIC_API_KEY="" \\
CLAUDE_CODE_EFFORT_LEVEL="auto" \\
CLAUDE_CODE_SUBAGENT_MODEL="dari/routing" \\
claude --model dari/routing`,
  },
  Codex: {
    label: "OpenAI Responses",
    file: "config.toml",
    description: "Use a dari.dev profile and let Codex send every request through your router.",
    code: `export DARI_ROUTING_API_KEY="dari_..."

# ~/.codex/dari.config.toml
model = "dari/routing"
model_provider = "dari"
model_reasoning_summary = "none"

[model_providers.dari]
name = "dari.dev"
base_url = "https://routing.dari.dev/v1"
env_key = "DARI_ROUTING_API_KEY"
wire_api = "responses"

codex --profile dari`,
  },
  Pi: {
    label: "OpenAI Chat Completions",
    file: "settings.json",
    description: "Add dari.dev as a provider and keep your Pi workflow unchanged.",
    code: `export DARI_ROUTING_API_KEY="dari_..."

# ~/.pi/agent/models.json
{
  "providers": {
    "dari": {
      "baseUrl": "https://routing.dari.dev/v1",
      "api": "openai-completions",
      "apiKey": "$DARI_ROUTING_API_KEY",
      "compat": {
        "sendSessionAffinityHeaders": true
      },
      "models": [{
        "id": "dari/routing",
        "name": "dari.dev Router",
        "reasoning": false,
        "contextWindow": 1000000
      }]
    }
  }
}

pi --provider dari --model dari/routing`,
  },
  "Other Agents": {
    label: "OpenAI-Compatible",
    file: ".env",
    description: "Any agent that supports a custom OpenAI-compatible base URL works too.",
    code: `# Point your existing client at dari.dev
DARI_BASE_URL="https://routing.dari.dev/v1"
DARI_MODEL="dari/routing"
DARI_API_KEY="dari_..."

# Keep your tools, streaming, and agent loop.`,
  },
} as const;

type AgentName = keyof typeof agentInstallations;

const agentNames = Object.keys(agentInstallations) as AgentName[];
const agentTabId = (name: AgentName) => `agent-tab-${name.toLowerCase().replace(/ /g, "-")}`;

function AgentInstallations() {
  const [agent, setAgent] = useState<AgentName>("Claude Code");
  const installation = agentInstallations[agent];

  const selectAgentFromKeyboard = (event: KeyboardEvent<HTMLButtonElement>, name: AgentName) => {
    const currentIndex = agentNames.indexOf(name);
    let nextIndex: number | undefined;

    if (event.key === "ArrowRight") nextIndex = (currentIndex + 1) % agentNames.length;
    if (event.key === "ArrowLeft") nextIndex = (currentIndex - 1 + agentNames.length) % agentNames.length;
    if (event.key === "Home") nextIndex = 0;
    if (event.key === "End") nextIndex = agentNames.length - 1;
    if (nextIndex === undefined) return;

    event.preventDefault();
    const nextAgent = agentNames[nextIndex];
    setAgent(nextAgent);
    document.getElementById(agentTabId(nextAgent))?.focus();
  };

  return (
    <section className="section agent-install-section" id="agents">
      <div className="page-shell agent-install-grid">
        <Reveal delay={60} className="agent-install-demo">
          <div className="agent-install-card">
            <div className="agent-tabs" role="tablist" aria-label="Choose your agent">
              {agentNames.map((name) => (
                <button
                  id={agentTabId(name)}
                  key={name}
                  type="button"
                  role="tab"
                  aria-selected={agent === name}
                  aria-controls="agent-install-panel"
                  tabIndex={agent === name ? 0 : -1}
                  onClick={() => setAgent(name)}
                  onKeyDown={(event) => selectAgentFromKeyboard(event, name)}
                >{name}</button>
              ))}
            </div>
            <div id="agent-install-panel" className="agent-install-panel" role="tabpanel" aria-labelledby={agentTabId(agent)} aria-live="polite">
              <div className="agent-install-meta">
                <span className="agent-protocol">{installation.label}</span>
                <p>{installation.description}</p>
              </div>
              <div className="agent-code-shell">
                <div className="agent-code-header">
                  <span><i /> Quick Setup</span>
                  <code>{installation.file}</code>
                </div>
                <pre><code>{installation.code}</code></pre>
              </div>
            </div>
          </div>
        </Reveal>
        <Reveal className="agent-install-copy">
          <div>
            <p className="eyebrow">Works Out Of The Box</p>
            <h2>Your Agent. Already Supported.</h2>
            <p className="section-lead">Run Claude Code, Codex, Pi, and other agents through dari.dev without rebuilding your workflow.</p>
          </div>
        </Reveal>
      </div>
    </section>
  );
}

function Integration() {
  return (
    <section className="section section-soft" id="integration">
      <div className="page-shell integration-grid">
        <Reveal>
          <div>
            <p className="eyebrow">Developer Integration</p>
            <h2>Change One Base URL. Keep The Rest.</h2>
            <p className="section-lead">Keep your client, tools, streaming, and agent loop unchanged. Route requests through dari.dev with the same OpenAI-compatible interface.</p>
            <a className="text-link" href={docsHref} target="_blank" rel="noreferrer">Read the Integration Docs <span aria-hidden="true">→</span></a>
          </div>
        </Reveal>
        <Reveal delay={70}>
          <figure className="code-sample">
            <figcaption><span>agent.py</span><span>Python</span></figcaption>
            <pre><code><span>client = OpenAI(</span>{"\n"}<span>  base_url=</span><b>"https://routing.dari.dev/&#123;router_id&#125;"</b>,{"\n"}<span>  api_key=os.environ[</span><b>"DARI_ROUTING_API_KEY"</b><span>],</span>{"\n"}<span>)</span>{"\n\n"}<span>response = client.chat.completions.create(</span>{"\n"}<span>  model=</span><b>"dari/routing"</b><span>,</span>{"\n"}<span>  messages=messages,</span>{"\n"}<span>)</span></code></pre>
          </figure>
        </Reveal>
      </div>
    </section>
  );
}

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

export default function Landing() {
  return <main><Nav /><Hero /><Evidence /><AgentInstallations /><Integration /><CTA /><Footer /></main>;
}

const plans = [
  {
    id: "free",
    name: "Free",
    price: "$0",
    per: "/mo",
    summary: "Trial credits and one-off top-ups.",
    features: ["All Router Types", "Trial Credits", "One-Off Top-Ups", "Bring Your Own Keys"],
    cta: { label: "Get Started", href: appHref, external: false },
    featured: false,
  },
  {
    id: "pro",
    name: "Pro",
    price: "$200",
    per: "/mo",
    summary: "$200 in credits every month.",
    features: ["Everything In Free", "$200 Monthly Credits", "Usage Controls"],
    cta: { label: "Start Pro", href: appHref, external: false },
    featured: true,
  },
  {
    id: "enterprise",
    name: "Enterprise",
    price: "Custom",
    per: null,
    summary: "Custom terms, limits, and support.",
    features: ["Custom Credit Terms", "Custom Concurrency", "Private Router SLM", "Procurement Support"],
    cta: { label: "Book a Call", href: demoHref, external: true },
    featured: false,
  },
] as const;

const billingModes = [
  { label: "Auto Router", detail: "$0.001 per selection call. Lease-served turns are free." },
  { label: "Your Own Key", detail: "Billed by your provider. Never touches your credits." },
  { label: "Your Subscription", detail: "Personal Codex or Claude Code plan. Not billed per token." },
] as const;

const faqs = [
  {
    q: "Do you mark up model tokens?",
    a: "No. Credits debit at the provider’s list price for whichever model ran.",
  },
  {
    q: "Can I use my own provider keys?",
    a: "Yes, per provider. That traffic bills to your provider and never touches your credits.",
  },
  {
    q: "What happens when credits run out?",
    a: "Managed requests return a 402 credit_exhausted. Top up, start Pro, or switch to your own key.",
  },
  {
    q: "Is the Auto Router billed separately?",
    a: "Yes — $0.001 per selection call, however many candidates it weighs. Lease-served turns are free.",
  },
  {
    q: "Can I cancel Pro?",
    a: "Yes, from the Usage page in the app.",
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
    <main>
      <Nav />
      <section className="pricing-hero page-shell">
        <Reveal>
          <p className="eyebrow">Pricing</p>
          <h1>Pay List Price For Tokens. Save By Routing.</h1>
          <p className="hero-copy">
            Every request goes to the cheapest model that clears your quality bar. What that model costs is what you pay.
          </p>
        </Reveal>
      </section>

      <section className="section pricing-plans-section" aria-labelledby="plans-heading">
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

      <section className="section section-soft" aria-labelledby="billing-heading">
        <div className="page-shell">
          <Reveal>
            <div className="billing-statement">
              <p className="eyebrow">Using the Router</p>
              <p className="billing-figure">$0</p>
              <h2 id="billing-heading">Added To Every Token You Route.</h2>
              <p className="section-lead">Point your base URL at dari.dev and call dari/routing. Credits debit at the provider’s list price, and the routing decision itself is free.</p>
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

      <section className="section" aria-labelledby="enterprise-heading">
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

      <section className="section faq-section" aria-labelledby="faq-heading">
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
      <Footer />
    </main>
  );
}

export function Footer() {
  return (
    <footer className="site-footer">
      <div className="page-shell footer-inner">
        <div><Logo footer /><p>Efficient model routing, bounded by your quality bar.</p></div>
        <div className="footer-links">
          <FooterLink href={docsHref}>Docs</FooterLink><FooterLink href="/pricing" external={false}>Pricing</FooterLink><FooterLink href={appHref} external={false}>App</FooterLink><FooterLink href={demoHref}>Book a Call</FooterLink>
        </div>
      </div>
      <div className="page-shell footer-bottom">© 2026 Mupt, Inc. All rights reserved.</div>
    </footer>
  );
}

function FooterLink({ href, children, external = true }: { href: string; children: ReactNode; external?: boolean }) {
  return <a href={href} {...(external ? { target: "_blank", rel: "noreferrer" } : {})}>{children}</a>;
}

import {
  useEffect,
  useRef,
  useState,
  type CSSProperties,
  type HTMLAttributes,
  type ReactNode,
} from "react";
import { Brand, DemoLink, SiteFooter } from "../shared";
import "./threshold.css";

function Reveal({
  children,
  className = "",
  delay = 0,
  style,
  ...props
}: HTMLAttributes<HTMLDivElement> & {
  children: ReactNode;
  delay?: number;
}) {
  const ref = useRef<HTMLDivElement>(null);
  const [visible, setVisible] = useState(false);

  useEffect(() => {
    const node = ref.current;
    if (!node) return;
    const observer = new IntersectionObserver((entries) => {
      if (entries.some((entry) => entry.isIntersecting)) {
        setVisible(true);
        observer.disconnect();
      }
    }, { threshold: 0 });
    observer.observe(node);
    return () => observer.disconnect();
  }, []);

  const revealStyle = delay
    ? ({ ...style, "--tm-reveal-delay": `${delay}ms` } as CSSProperties)
    : style;

  return (
    <div
      {...props}
      ref={ref}
      className={`tm-reveal${visible ? " is-visible" : ""}${className ? ` ${className}` : ""}`}
      style={revealStyle}
    >
      {children}
    </div>
  );
}

function useVisibleMotion<T extends Element>() {
  const ref = useRef<T>(null);
  const [running, setRunning] = useState(false);

  useEffect(() => {
    const element = ref.current;
    if (!element) return;
    const motion = window.matchMedia("(prefers-reduced-motion: reduce)");
    let visible = false;
    const update = () => setRunning(visible && !motion.matches);
    const observer = new IntersectionObserver(([entry]) => {
      visible = entry.isIntersecting;
      update();
    }, { threshold: 0.08 });
    observer.observe(element);
    motion.addEventListener("change", update);
    return () => {
      observer.disconnect();
      motion.removeEventListener("change", update);
    };
  }, []);

  return { ref, running };
}

function TechnicalHeroCurrent() {
  const { ref, running } = useVisibleMotion<HTMLDivElement>();

  return (
    <div className={`tm-hero-current${running ? " is-running" : ""}`} ref={ref} aria-hidden="true">
      <svg viewBox="0 0 1200 360" preserveAspectRatio="xMidYMid slice">
        <defs>
          <linearGradient id="tm-current-fade" x1="0" x2="1">
            <stop offset="0" stopColor="#1f6946" stopOpacity="0" />
            <stop offset=".18" stopColor="#0d4e31" stopOpacity=".8316" />
            <stop offset=".72" stopColor="#0d4e31" stopOpacity=".945" />
            <stop offset="1" stopColor="#1f6946" stopOpacity="0" />
          </linearGradient>
          <filter id="tm-current-glow" x="-40%" y="-300%" width="180%" height="700%">
            <feGaussianBlur stdDeviation="4" />
          </filter>
        </defs>

        <g className="tm-token-guides" transform="translate(0 180) scale(1 1.24) translate(0 -180)">
          <path d="M-20 62 H510 C650 62 675 174 800 174" />
          <path d="M-20 108 H520 C650 108 680 176 800 176" />
          <path d="M-20 152 H545 C650 152 690 178 800 178" />
          <path d="M-20 208 H545 C650 208 690 182 800 182" />
          <path d="M-20 252 H520 C650 252 680 184 800 184" />
          <path d="M-20 298 H510 C650 298 675 186 800 186" />
        </g>

        <g className="tm-token-streams" transform="translate(0 180) scale(1 1.24) translate(0 -180)">
          <path className="tm-token-stream tm-token-stream-a" d="M-20 62 H510 C650 62 675 174 800 174" />
          <path className="tm-token-stream tm-token-stream-b" d="M-20 108 H520 C650 108 680 176 800 176" />
          <path className="tm-token-stream tm-token-stream-c" d="M-20 152 H545 C650 152 690 178 800 178" />
          <path className="tm-token-stream tm-token-stream-d" d="M-20 208 H545 C650 208 690 182 800 182" />
          <path className="tm-token-stream tm-token-stream-e" d="M-20 252 H520 C650 252 680 184 800 184" />
          <path className="tm-token-stream tm-token-stream-f" d="M-20 298 H510 C650 298 675 186 800 186" />
        </g>

        <circle className="tm-merge-point" cx="785" cy="180" r="3" />
      </svg>
    </div>
  );
}

function BenchmarkProof() {
  const highlights = [
    ["2.6×", "Cheaper", "Than the lowest-cost comparison run on the full suite."],
    ["4.7%", "Higher Accuracy", "Than that lower-performing, higher-cost comparison run."],
    ["7×", "Cheaper", "Than Fable 5 + Claude Code, within roughly four accuracy points."],
  ] as const;

  const costs = [
    ["Dari", "$76", "is-dari"],
    ["GPT-5.6 Luna", "$241", "is-luna"],
    ["Fable 5", "$553", "is-fable"],
  ] as const;

  return (
    <Reveal className="tm-benchmark" delay={80}>
      <h3 className="tm-benchmark-title">Terminal-Bench 2.1 <span>(89-Task Suite)</span></h3>
      <div className="tm-benchmark-main">
        <div className="tm-benchmark-results">
          {highlights.map(([value, claim, detail]) => <p key={value}><strong>{value}</strong><span>{claim}</span><small>{detail}</small></p>)}
        </div>
        <div className="tm-benchmark-bars" role="img" aria-label="Terminal-Bench 2.1 total cost. Dari cost 76 dollars, GPT-5.6 Luna cost 241 dollars, and Fable 5 cost 553 dollars.">
          {costs.map(([model, cost, className]) => <div className={`tm-cost-row ${className}`} key={model}><div><i /></div><p><strong>{model}</strong><span>{cost}</span></p></div>)}
        </div>
      </div>
      <div className="tm-benchmark-note">
        <p>Comparisons are calculated from the published Terminal-Bench 2.1 runs shown in our methodology. Cost ratios are rounded. <a href="https://dari.dev/blog/auto-routing-models" target="_blank" rel="noreferrer">Read The Benchmark Methodology <span aria-hidden="true">→</span></a></p>
      </div>
    </Reveal>
  );
}

function GroupGlyph() {
  return <svg viewBox="0 0 44 34" aria-hidden="true" focusable="false"><circle cx="22" cy="8" r="5" /><path d="M12 28c.3-7.2 3.6-10.8 10-10.8S31.7 20.8 32 28" /><circle cx="8" cy="13" r="3.5" /><path d="M1.5 30c.2-5.3 2.4-8 6.5-8 2 0 3.6.6 4.7 1.7" /><circle cx="36" cy="13" r="3.5" /><path d="M42.5 30c-.2-5.3-2.4-8-6.5-8-2 0-3.6.6-4.7 1.7" /></svg>;
}

const desktopSpreadRoutes = [
  "M50 50 C44 46 38 32 27 30",
  "M50 50 C56 46 62 32 73 30",
  "M50 50 C43 55 38 68 27 70",
  "M50 50 C57 55 62 68 73 70",
] as const;

const mobileSpreadRoutes = [
  "M41 50 C44 47 44 15 47 12",
  "M41 50 C44 49 44 39 47 37.5",
  "M41 50 C44 51 44 61 47 62.5",
  "M41 50 C44 53 44 85 47 88",
] as const;

function SpreadLinks({ mobile = false }: { mobile?: boolean }) {
  const routes = mobile ? mobileSpreadRoutes : desktopSpreadRoutes;
  const svgRef = useRef<SVGSVGElement>(null);

  useEffect(() => {
    const svg = svgRef.current;
    if (!svg) return;
    const motion = window.matchMedia("(prefers-reduced-motion: reduce)");
    let visible = false;
    const update = () => {
      svg.classList.toggle("is-running", visible && !motion.matches);
      if (visible && !motion.matches) svg.unpauseAnimations();
      else svg.pauseAnimations();
    };
    const observer = new IntersectionObserver(([entry]) => {
      visible = entry.isIntersecting;
      update();
    }, { threshold: 0.08 });
    observer.observe(svg);
    motion.addEventListener("change", update);
    return () => {
      observer.disconnect();
      motion.removeEventListener("change", update);
    };
  }, []);

  return (
    <svg ref={svgRef} className={`tm-spread-links${mobile ? " tm-spread-links-mobile" : ""}`} viewBox="0 0 100 100" preserveAspectRatio="none" aria-hidden="true">
      <defs>
        <marker id={`tm-spread-arrow-${mobile ? "mobile" : "desktop"}`} viewBox="0 0 8 8" refX="7" refY="4" markerWidth="5" markerHeight="5" orient="auto"><path d="M1 1L7 4L1 7" /></marker>
        {mobile ? (
          <clipPath id="tm-spread-current-clip-mobile"><rect x="0" y="0" width="46.1" height="100" /></clipPath>
        ) : (
          <>
            <clipPath id="tm-spread-current-clip-left"><rect x="29" y="0" width="71" height="100" /></clipPath>
            <clipPath id="tm-spread-current-clip-right"><rect x="0" y="0" width="71" height="100" /></clipPath>
          </>
        )}
      </defs>
      {routes.map((route, index) => {
        const routeId = `tm-spread-${mobile ? "mobile" : "desktop"}-${index + 1}`;
        const markerId = `tm-spread-arrow-${mobile ? "mobile" : "desktop"}`;
        const currentClip = mobile ? "tm-spread-current-clip-mobile" : `tm-spread-current-clip-${index % 2 === 0 ? "left" : "right"}`;
        return <g key={routeId}>
          <path id={routeId} className="tm-spread-route" d={route} markerEnd={`url(#${markerId})`} />
          <path className={`tm-spread-current tm-spread-current-${index + 1}`} d={route} pathLength="100" clipPath={`url(#${currentClip})`} />
        </g>;
      })}
    </svg>
  );
}

function PracticeSpread() {
  const teams = ["Partnerships", "Customer Success", "Marketing", "Regional Sales"];

  return (
    <Reveal className="tm-spread-graphic" delay={80} role="img" aria-label="A team member in Enterprise Sales creates a skill that is added by team members in Partnerships, Customer Success, Marketing, and Regional Sales.">
      <SpreadLinks />
      <SpreadLinks mobile />
      <div className="tm-spread-hub"><GroupGlyph /><strong>Enterprise Sales</strong><span><i aria-hidden="true">✓</i>Skill Created</span></div>
      {teams.map((team, index) => (
        <div className={`tm-spread-team tm-spread-team-${index + 1}`} key={team}><GroupGlyph /><strong>{team}</strong><span><i aria-hidden="true">+</i>Added Skill</span></div>
      ))}
    </Reveal>
  );
}

const connectedTools = [
  ["Claude Cowork", "claude"],
  ["ChatGPT Work", "openai"],
  ["Claude Code", "claude"],
  ["Codex", "openai"],
] as const;

function ToolIcon({ type }: { type: (typeof connectedTools)[number][1] }) {
  if (type === "claude") {
    return <svg viewBox="0 0 24 24" aria-hidden="true" focusable="false"><path d="m4.714 15.956 4.718-2.648.079-.23-.079-.128h-.23l-.79-.048-6.073-.268-1.835-.34-.534-.704.055-.352.48-.322.685.061 6.653.516.388-.158-.237-.194-5.886-3.884-.722-.492-.158-1.008.656-.722.88.06.225.061 5.796 4.31.146-.104.018-.073-4.405-7.998-.17-.619c-.061-.255-.104-.467-.104-.728L6.287.134 6.7 0l.996.134.419.364 3.672 8.37.242.832.091.255h.158v-.146l.728-7.255.377-.91.747-.492.582.28.48.685-.067.444-1.208 6.697h.213l.243-.243 4.93-6.09.546-.431h1.032l.759 1.129-.34 1.166-4.844 6.159.073.11.188-.019 7.068-1.202.832.389.091.394-.328.808-7.717 1.76-.043.031.049.061 6.959.407.789.522.474.638-.079.486-1.214.619-6.776-1.627h-.182v.109l6.574 6.347.128.577-.322.455-.34-.049-5.06-4.025h-.128v.17l2.787 4.171.122 1.081-.17.352-.608.213-.668-.122-4.511-6.274-.14.079-.674 7.255-.316.37-.729.28-.607-.462-.322-.747 1.252-6.83-.012-.043-.14.018-5.336 6.758-.413.164-.716-.37.067-.662 5.155-6.594-.006-.158h-.055l-6.338 4.116-1.13.146-.485-.456.06-.746.231-.243 1.907-1.312Z" /></svg>;
  }
  return <svg viewBox="0 0 24 24" aria-hidden="true" focusable="false"><path d="M22.282 9.821a5.985 5.985 0 0 0-.516-4.911 6.046 6.046 0 0 0-6.51-2.9A6.065 6.065 0 0 0 4.981 4.182a5.985 5.985 0 0 0-3.998 2.9 6.046 6.046 0 0 0 .743 7.097 5.98 5.98 0 0 0 .511 4.91 6.051 6.051 0 0 0 6.514 2.9A5.985 5.985 0 0 0 13.26 24a6.056 6.056 0 0 0 5.772-4.206 5.99 5.99 0 0 0 3.997-2.9 6.056 6.056 0 0 0-.747-7.073Zm-9.022 12.608a4.476 4.476 0 0 1-2.877-1.04l4.92-2.84a.795.795 0 0 0 .393-.681v-6.736l2.02 1.168a.071.071 0 0 1 .038.052v5.583a4.504 4.504 0 0 1-4.494 4.494Zm-9.661-4.125a4.47 4.47 0 0 1-.534-3.014l4.925 2.843a.771.771 0 0 0 .781 0l5.842-3.369v2.333a.08.08 0 0 1-.033.061L9.74 19.95a4.499 4.499 0 0 1-6.141-1.646ZM2.341 7.896a4.485 4.485 0 0 1 2.365-1.973V11.6c0 .28.148.538.388.677l5.814 3.354-2.02 1.168a.076.076 0 0 1-.071 0l-4.83-2.786A4.504 4.504 0 0 1 2.34 7.872Zm16.596 3.855-5.833-3.387L15.12 7.2a.076.076 0 0 1 .071 0l4.83 2.791a4.494 4.494 0 0 1-.676 8.104v-5.677a.79.79 0 0 0-.407-.667Zm2.011-3.023-4.916-2.867a.776.776 0 0 0-.785 0L9.409 9.23V6.897a.066.066 0 0 1 .028-.061l4.83-2.787a4.499 4.499 0 0 1 6.681 4.66ZM8.307 12.863l-2.02-1.164a.08.08 0 0 1-.038-.056V6.074a4.499 4.499 0 0 1 7.376-3.453l-.142.08-4.778 2.758a.795.795 0 0 0-.393.681Zm1.097-2.365 2.602-1.5 2.607 1.5v3l-2.597 1.5-2.607-1.5Z" /></svg>;
}

const policies = [
  ["quality", "Your Evals Set The Bar", "Every route must clear your standard."],
  ["budget", "Control Spend By Team", "Apply team caps before spend occurs."],
  ["provider", "Keep Vendor Choice Open", "Use OpenAI, Anthropic, or Fireworks."],
  ["data", "Zero Data Retention", "Set Retention By Router."],
] as const;

function PolicyGraphic({ type }: { type: (typeof policies)[number][0] }) {
  return <img className="tm-policy-graphic" src={`/landing/policy-${type}.jpg`} alt="" loading="lazy" decoding="async" />;
}

export default function Threshold() {
  return (
    <main className="tm">
      <nav className="tm-nav tm-shell" aria-label="Main Navigation">
        <Brand />
        <div><a href="#proof">Savings</a><a href="#spread">Adoption</a><a href="#policy">Controls</a></div>
        <DemoLink className="tm-demo-small" />
      </nav>

      <section className="tm-hero" id="workflows">
        <div className="tm-shell tm-hero-inner">
          <Reveal className="tm-hero-copy">
            <h1 aria-label="Scale AI Across Teams. Control The Cost.">
              <span className="tm-title-pair" aria-hidden="true">
                <span>Scale AI Across</span>
                <span>Teams. Control</span>
              </span>
              <span className="tm-title-line" aria-hidden="true">The Cost.</span>
            </h1>
            <p>
              <span className="tm-tool-payoff">Save on your <strong className="tm-tool-emphasis">Claude Cowork</strong> and <strong className="tm-tool-emphasis">ChatGPT Work</strong> spend.</span>
              <span className="tm-routing-payoff">With <strong className="tm-dari-emphasis">Dari</strong>, routine work moves to less expensive models<br />when it clears the quality bar you set.</span>
            </p>
            <div className="tm-actions"><DemoLink className="tm-demo-primary tm-demo-hero" /></div>
          </Reveal>
          <TechnicalHeroCurrent />
        </div>
      </section>

      <section className="tm-economics" id="proof">
        <div className="tm-shell">
          <Reveal className="tm-economics-copy"><h2>More Agent Work For The Same Budget.</h2><p>Dari achieved scores comparable to frontier models across benchmarks<br /><span className="tm-cost-emphasis">at a fraction of the cost.</span></p></Reveal>
          <BenchmarkProof />
        </div>
      </section>

      <section className="tm-visibility tm-shell" id="spread">
        <Reveal className="tm-section-copy">
          <h2>When One Team Finds A Better Way, Make It Spread.</h2>
          <p className="tm-adoption-highlight"><span className="tm-adoption-lead">See which skills are effective and often used</span><br />then spread them to other team members and<br />accelerate adoption.</p>
        </Reveal>
        <PracticeSpread />
      </section>

      <section className="tm-tools" id="tools">
        <div className="tm-shell">
          <Reveal className="tm-tools-copy"><h2><span>Keep The Tools.</span><span>Add Control.</span></h2><p><mark>Change one base URL or profile entry.</mark><span className="tm-payoff-emphasis">Your teams keep working.</span></p></Reveal>
          <Reveal className="tm-reveal-fill" delay={80}><ul>{connectedTools.map(([tool, icon]) => <li key={tool}><strong><ToolIcon type={icon} />{tool}</strong><span><i aria-hidden="true">✓</i>Works Unchanged</span></li>)}</ul></Reveal>
        </div>
      </section>

      <section className="tm-policy tm-shell" id="policy">
        <Reveal className="tm-section-copy"><h2>Set Rules Once.</h2><p>Control quality, budgets, providers, and retention across every tool.</p></Reveal>
        <Reveal className="tm-policy-cards" delay={80}>
          {policies.map(([type, title, description]) => <article key={type}><div className="tm-policy-visual"><PolicyGraphic type={type} /></div><div className="tm-policy-copy"><h3>{title}</h3><p>{description}</p></div></article>)}
        </Reveal>
      </section>

      <section className="tm-close" id="close">
        <div className="tm-shell tm-close-inner">
          <Reveal className="tm-close-copy">
            <h2>Spend Less. Spread What Works.</h2>
            <div>
              <p>Keep the rollout moving. We’ll show where routine work can move off frontier models.</p>
              <DemoLink className="tm-demo-primary">Get Your Savings Estimate</DemoLink>
            </div>
          </Reveal>
        </div>
      </section>
      <SiteFooter className="tm-footer" />
    </main>
  );
}

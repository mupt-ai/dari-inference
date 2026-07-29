import {
  useEffect,
  useMemo,
  useRef,
  useState,
  type AnchorHTMLAttributes,
  type ReactNode,
} from "react";

const demoHref = "https://calendly.com/avyay-dari/30min";
const appHref = "https://app.dari.dev/login";
const docsHref = "https://docs.dari.dev";

const buttonVariantClasses = {
  primary: "bg-foreground text-background hover:bg-foreground/90",
  outline:
    "border border-border text-foreground hover:border-brand-dark hover:text-brand",
} as const;

type LinkButtonProps = Omit<
  AnchorHTMLAttributes<HTMLAnchorElement>,
  "className"
> & {
  children: ReactNode;
  variant?: keyof typeof buttonVariantClasses;
  compact?: boolean;
  fullWidth?: boolean;
};

function LinkButton({
  children,
  variant = "outline",
  compact = false,
  fullWidth = false,
  ...anchorProps
}: LinkButtonProps) {
  return (
    <a
      {...anchorProps}
      className={[
        "inline-flex items-center justify-center whitespace-nowrap text-sm font-medium transition-colors focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-brand",
        compact ? "h-9 px-4" : "h-11 px-5",
        fullWidth ? "w-full" : "",
        buttonVariantClasses[variant],
      ].join(" ")}
    >
      {children}
    </a>
  );
}

function prefersReducedMotion(): boolean {
  return (
    typeof window !== "undefined" &&
    window.matchMedia("(prefers-reduced-motion: reduce)").matches
  );
}

function Reveal({
  children,
  delay = 0,
  className = "",
}: {
  children: ReactNode;
  delay?: number;
  className?: string;
}) {
  const ref = useRef<HTMLDivElement>(null);
  const [visible, setVisible] = useState(false);

  useEffect(() => {
    const node = ref.current;
    if (!node) {
      return;
    }
    const observer = new IntersectionObserver(
      (entries) => {
        if (entries.some((entry) => entry.isIntersecting)) {
          setVisible(true);
          observer.disconnect();
        }
      },
      { threshold: 0 }
    );
    observer.observe(node);
    return () => observer.disconnect();
  }, []);

  return (
    <div
      ref={ref}
      className={["reveal", visible ? "is-visible" : "", className].join(" ")}
      style={delay ? { transitionDelay: `${delay}ms` } : undefined}
    >
      {children}
    </div>
  );
}

type CodeToken = { text: string; cls?: string };

const codeLines: CodeToken[][] = [
  [
    { text: "from", cls: "text-muted-foreground" },
    { text: " openai " },
    { text: "import", cls: "text-muted-foreground" },
    { text: " OpenAI" },
  ],
  [{ text: "" }],
  [{ text: "client = OpenAI(" }],
  [
    { text: "    base_url=" },
    { text: '"https://routing.dari.dev/{router_id}"', cls: "text-brand" },
    { text: "," },
  ],
  [
    { text: "    api_key=os.environ[" },
    { text: '"DARI_ROUTING_API_KEY"', cls: "text-brand" },
    { text: "]," },
  ],
  [{ text: ")" }],
  [{ text: "" }],
  [{ text: "reply = client.chat.completions.create(" }],
  [
    { text: "    model=" },
    { text: '"dari/routing"', cls: "text-brand" },
    { text: "," },
    { text: "  # Dari picks the model", cls: "text-muted-foreground" },
  ],
  [
    { text: "    messages=[{" },
    { text: '"role"', cls: "text-brand" },
    { text: ": " },
    { text: '"user"', cls: "text-brand" },
    { text: ", " },
    { text: '"content"', cls: "text-brand" },
    { text: ": " },
    { text: '"..."', cls: "text-brand" },
    { text: "}]," },
  ],
  [{ text: ")" }],
];

const routedRequests = [
  { task: "classify_intent", model: "deepseek-v4-flash", cost: 0.0002 },
  { task: "extract_invoice_fields", model: "glm-5.2", cost: 0.0005 },
  { task: "summarize_thread", model: "deepseek-v4-flash", cost: 0.0003 },
  { task: "plan_db_migration", model: "claude-fable-5", cost: 0.0341 },
  { task: "generate_sql", model: "glm-5.2", cost: 0.0006 },
  { task: "triage_ticket", model: "deepseek-v4-flash", cost: 0.0002 },
  { task: "review_diff", model: "gpt-5.5", cost: 0.0129 },
  { task: "draft_reply", model: "glm-5.2", cost: 0.0004 },
  { task: "dedupe_records", model: "deepseek-v4-flash", cost: 0.0002 },
  { task: "refactor_module", model: "gpt-5.5", cost: 0.0142 },
];

const faqItems: { question: string; answer: ReactNode }[] = [
  {
    question: "What happens to prompt caching when you switch models?",
    answer: (
      <p>
        Switching models mid-session normally wrecks cache accounting. Dari
        tracks which of the existing context is cache-eligible on the new
        model and counts everything after the switch as fresh input. When a
        provider reports cached-token usage we use its numbers; otherwise we
        estimate, so usage and cost stay accurate.
      </p>
    ),
  },
  {
    question: "Do I get a custom router model?",
    answer: (
      <p>
        Use your own routing rules or Dari's SLM router trained on coding agent
        traces. Enterprises can also train their own SLM for their traffic and
        use case. <FaqLink href={demoHref}>Book a call</FaqLink> for custom
        models.
      </p>
    ),
  },
  {
    question: "Which models can the router choose from?",
    answer: (
      <p>
        Only the ones you enable. Each router declares its enabled models —
        OpenAI, Anthropic, and Fireworks-hosted open-weight models — and every
        request resolves to one of them. Bring your own provider keys or use
        managed ones.
      </p>
    ),
  },
  {
    question: "What do I have to change in my code?",
    answer: (
      <p>
        The base URL and API key. Your OpenAI or Anthropic client, tools,
        streaming, and agent loop stay exactly as they are, and{" "}
        <FaqLink href={docsHref}>the docs</FaqLink> cover Claude Code, Codex,
        and Pi setups.
      </p>
    ),
  },
];

function FaqLink({ href, children }: { href: string; children: ReactNode }) {
  return (
    <a
      href={href}
      target="_blank"
      rel="noreferrer"
      className="text-brand underline decoration-brand-dark underline-offset-4 hover:decoration-brand"
    >
      {children}
    </a>
  );
}

export default function Landing() {
  return (
    <main className="min-h-screen overflow-x-clip bg-background text-foreground">
      <Nav />
      <div className="mx-auto w-full max-w-6xl border-x border-border">
        <Hero />
        <RouterShowcase />
        <Integrations />
        <Benchmarks />
        <FAQ />
        <CTA />
      </div>
      <Footer />
    </main>
  );
}

export function Nav() {
  return (
    <header className="sticky top-0 z-40 border-b border-border bg-background">
      <nav className="mx-auto flex h-14 w-full max-w-6xl items-center justify-between px-4 sm:px-8">
        <Logo />
        <div className="flex items-center gap-5 sm:gap-6">
          <a
            href={docsHref}
            target="_blank"
            rel="noreferrer"
            className="hidden text-sm text-muted-foreground transition-colors hover:text-foreground focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-brand sm:inline"
          >
            Docs
          </a>
          <a
            href="/pricing"
            className="text-sm text-muted-foreground transition-colors hover:text-foreground focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-brand"
          >
            Pricing
          </a>
          <LinkButton href={appHref} variant="primary" compact>
            Get Started
          </LinkButton>
        </div>
      </nav>
    </header>
  );
}

function Hero() {
  const [typingDone, setTypingDone] = useState(false);

  return (
    <section className="grid grid-cols-1 gap-12 px-4 py-14 sm:px-8 sm:py-20 lg:grid-cols-[1fr_minmax(0,30rem)] lg:items-center lg:gap-16">
      <div>
        <p className="text-xs uppercase tracking-widest text-brand">
          The Routing Layer for AI Agents
        </p>
        <h1 className="mt-4 text-4xl font-medium leading-[1.2] tracking-tight sm:text-5xl sm:leading-[1.2]">
          Run More Agents.
          <br />
          Spend the Same.
        </h1>
        <p className="mt-5 max-w-[46ch] text-sm leading-relaxed text-muted-foreground sm:text-base">
          A drop-in router that picks the cheapest model that clears your
          quality bar.
        </p>
        <div className="mt-8 flex flex-wrap gap-3">
          <LinkButton
            href={demoHref}
            target="_blank"
            rel="noreferrer"
            variant="primary"
          >
            Book a Call
          </LinkButton>
          <LinkButton href={docsHref} target="_blank" rel="noreferrer">
            Read the Docs
          </LinkButton>
        </div>
      </div>
      <div className="min-w-0">
        <TypingCodePanel onDone={() => setTypingDone(true)} />
        <RouterLog active={typingDone} />
      </div>
    </section>
  );
}

function TypingCodePanel({ onDone }: { onDone: () => void }) {
  const totalChars = useMemo(
    () =>
      codeLines.reduce(
        (sum, line) =>
          sum + line.reduce((lineSum, token) => lineSum + token.text.length, 0),
        0
      ),
    []
  );
  const [shown, setShown] = useState(() =>
    prefersReducedMotion() ? totalChars : 0
  );
  const done = shown >= totalChars;
  const doneRef = useRef(false);

  useEffect(() => {
    if (done) {
      if (!doneRef.current) {
        doneRef.current = true;
        onDone();
      }
      return;
    }
    const interval = window.setInterval(() => {
      setShown((count) => Math.min(count + 2, totalChars));
    }, 24);
    return () => window.clearInterval(interval);
  }, [done, onDone, totalChars]);

  let remaining = shown;

  return (
    <figure className="border border-border bg-card">
      <figcaption className="flex items-center justify-between border-b border-border px-4 py-2.5">
        <span className="text-xs text-muted-foreground">agent.py</span>
        <span className="text-[10px] uppercase tracking-widest text-brand">
          The Only Change
        </span>
      </figcaption>
      <pre className="overflow-x-auto p-4 text-xs leading-6 sm:p-5">
        <code>
          {codeLines.map((line, lineIndex) => {
            const lineLength = line.reduce(
              (sum, token) => sum + token.text.length,
              0
            );
            const lineShown = Math.max(0, Math.min(remaining, lineLength));
            const caretHere = !done && remaining >= 0 && remaining < lineLength;
            remaining -= lineLength;

            let taken = lineShown;
            return (
              <span key={lineIndex} className="block min-h-6 whitespace-pre">
                {line.map((token, tokenIndex) => {
                  const slice = token.text.slice(0, Math.max(0, taken));
                  taken -= token.text.length;
                  return slice ? (
                    <span key={tokenIndex} className={token.cls}>
                      {slice}
                    </span>
                  ) : null;
                })}
                {caretHere ? (
                  <span aria-hidden="true" className="landing-caret text-brand">
                    ▍
                  </span>
                ) : null}
              </span>
            );
          })}
        </code>
      </pre>
    </figure>
  );
}

function RouterLog({ active }: { active: boolean }) {
  const reduced = useMemo(prefersReducedMotion, []);
  const [log, setLog] = useState(() => {
    const entries = routedRequests
      .slice(0, reduced ? 5 : 3)
      .map((request, id) => ({ id, ...request }));

    return {
      entries,
      nextId: entries.length,
      nextIndex: entries.length % routedRequests.length,
      spend: entries.reduce((sum, entry) => sum + entry.cost, 0),
    };
  });

  useEffect(() => {
    if (!active || reduced) {
      return;
    }
    const interval = window.setInterval(() => {
      setLog((current) => {
        const request = routedRequests[current.nextIndex];
        return {
          entries: [
            ...current.entries,
            { id: current.nextId, ...request },
          ].slice(-5),
          nextId: (current.nextId + 1) % 1000,
          nextIndex: (current.nextIndex + 1) % routedRequests.length,
          spend: current.spend + request.cost,
        };
      });
    }, 1500);
    return () => window.clearInterval(interval);
  }, [active, reduced]);

  return (
    <div className="mt-3 border border-border bg-card">
      <div className="flex items-center justify-between border-b border-border px-4 py-2.5">
        <span className="text-[10px] uppercase tracking-widest text-muted-foreground">
          Router Log
        </span>
        <span className="text-[10px] uppercase tracking-widest text-muted-foreground">
          Spend{" "}
          <span className="text-foreground">${log.spend.toFixed(4)}</span>
        </span>
      </div>
      <div className="flex h-36 flex-col justify-end overflow-hidden px-4 py-2">
        {log.entries.map((entry) => (
          <div
            key={entry.id}
            className="landing-log-entry flex items-baseline gap-3 py-1 text-[11px] leading-5"
          >
            <span className="truncate text-muted-foreground">
              {entry.task}
            </span>
            <span className="ml-auto whitespace-nowrap">
              <span className="text-muted-foreground">→ </span>
              <span className="text-brand">{entry.model}</span>
            </span>
            <span className="w-16 whitespace-nowrap text-right text-foreground/80">
              ${entry.cost.toFixed(4)}
            </span>
          </div>
        ))}
      </div>
    </div>
  );
}

const routerTypes = [
  {
    id: "yaml",
    index: "01",
    title: "Describe Your Router",
    body: "Your rules choose a model for each request.",
  },
  {
    id: "slm",
    index: "02",
    title: "Finetuned SLM Router",
    body: "A selector model finetuned on coding environments chooses an enabled model for each request.",
  },
] as const;

const slmExamples = [
  {
    prompt: '"cancel my subscription"',
    model: "deepseek-v4-flash",
    reason: "simple intent, the cheapest model clears the bar",
  },
  {
    prompt: '"refactor the billing retry logic"',
    model: "claude-fable-5",
    reason: "hard code change, needs a frontier model",
  },
  {
    prompt: '"summarize this 60k-token thread"',
    model: "gpt-5.5",
    reason: "long context, mid-tier is enough",
  },
];

const yamlLines: CodeToken[][] = [
  [
    { text: "name", cls: "text-muted-foreground" },
    { text: ": Support Agent" },
  ],
  [
    { text: "enabled_models", cls: "text-muted-foreground" },
    { text: ":" },
  ],
  [
    { text: "  - " },
    { text: "openai/gpt-5.5", cls: "text-brand" },
  ],
  [
    { text: "  - " },
    { text: "anthropic/claude-fable-5", cls: "text-brand" },
  ],
  [
    { text: "  - " },
    {
      text: "fireworks/deepseek-ai/DeepSeek-V4-Flash",
      cls: "text-brand",
    },
  ],
  [
    { text: "provider_key_sources", cls: "text-muted-foreground" },
    { text: ":" },
  ],
  [
    { text: "  openai", cls: "text-muted-foreground" },
    { text: ": managed" },
  ],
  [
    { text: "  anthropic", cls: "text-muted-foreground" },
    { text: ": managed" },
  ],
  [
    { text: "  fireworks", cls: "text-muted-foreground" },
    { text: ": managed" },
  ],
  [
    { text: "routing_strategy", cls: "text-muted-foreground" },
    { text: ": custom" },
  ],
  [
    { text: "custom_config", cls: "text-muted-foreground" },
    { text: ":" },
  ],
  [{ text: "  rules", cls: "text-muted-foreground" }, { text: ":" }],
  [
    { text: "    - when", cls: "text-muted-foreground" },
    { text: ": code review or refactoring" },
  ],
  [
    { text: "      use", cls: "text-muted-foreground" },
    { text: ": " },
    { text: "openai/gpt-5.5", cls: "text-brand" },
  ],
  [
    { text: "    - when", cls: "text-muted-foreground" },
    { text: ": customer-facing reply, high stakes" },
  ],
  [
    { text: "      use", cls: "text-muted-foreground" },
    { text: ": " },
    { text: "anthropic/claude-fable-5", cls: "text-brand" },
  ],
  [
    { text: "  default", cls: "text-muted-foreground" },
    { text: ": " },
    {
      text: "fireworks/deepseek-ai/DeepSeek-V4-Flash",
      cls: "text-brand",
    },
  ],
];

function SlmPanel() {
  return (
    <div className="flex justify-center">
      <div className="w-full max-w-2xl divide-y divide-border border border-border bg-background">
        {slmExamples.map((example) => (
          <div key={example.prompt} className="px-4 py-3">
            <div className="flex items-baseline justify-between gap-4">
              <span className="truncate text-[11px] text-foreground">
                {example.prompt}
              </span>
              <span className="whitespace-nowrap text-[11px]">
                <span className="text-muted-foreground">→ </span>
                <span className="text-brand">{example.model}</span>
              </span>
            </div>
            <p className="mt-1 text-[11px] text-muted-foreground">
              {example.reason}
            </p>
          </div>
        ))}
      </div>
    </div>
  );
}

function YamlPanel() {
  return (
    <div className="flex justify-center">
      <pre className="w-full max-w-2xl overflow-x-auto border border-border bg-background p-4 text-[11px] leading-[18px]">
        <code>
          {yamlLines.map((line, lineIndex) => (
            <span key={lineIndex} className="block whitespace-pre">
              {line.map((token, tokenIndex) => (
                <span key={tokenIndex} className={token.cls}>
                  {token.text}
                </span>
              ))}
            </span>
          ))}
        </code>
      </pre>
    </div>
  );
}

function SectionHeading({
  kicker,
  children,
}: {
  kicker?: string;
  children: ReactNode;
}) {
  return (
    <div>
      {kicker ? (
        <p className="text-xs uppercase tracking-widest text-brand">{kicker}</p>
      ) : null}
      <h2
        className={[
          kicker ? "mt-3" : "",
          "text-2xl font-medium tracking-tight sm:text-3xl",
        ].join(" ")}
      >
        {children}
      </h2>
    </div>
  );
}

function SectionMarks() {
  return (
    <span
      aria-hidden="true"
      className="pointer-events-none absolute inset-x-0 top-0 hidden select-none min-[1200px]:block"
    >
      <span className="absolute left-0 top-0 -translate-x-1/2 -translate-y-1/2 text-sm leading-none text-muted-foreground/50">
        +
      </span>
      <span className="absolute right-0 top-0 -translate-y-1/2 translate-x-1/2 text-sm leading-none text-muted-foreground/50">
        +
      </span>
    </span>
  );
}

function RouterShowcase() {
  const [active, setActive] = useState(0);
  const activeType = routerTypes[active];

  return (
    <section className="relative border-t border-border px-4 py-14 sm:px-8 sm:py-20">
      <SectionMarks />
      <Reveal>
        <SectionHeading kicker="Routing Policy">
          Your Router. Fully Customizable.
          <span className="mt-2 block text-base font-normal text-muted-foreground sm:text-lg">
            Describe Your Router or Use the Finetuned SLM Router.
          </span>
        </SectionHeading>
      </Reveal>
      <Reveal delay={90}>
        <div className="mt-5 grid grid-cols-1 divide-y divide-border border border-border sm:mt-6 sm:grid-cols-2 sm:divide-x sm:divide-y-0">
          {routerTypes.map((type, index) => (
            <button
              key={type.id}
              type="button"
              onClick={() => setActive(index)}
              aria-current={index === active}
              className={[
                "flex h-full flex-col items-stretch justify-start p-4 text-left transition-colors focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-brand",
                index === active ? "bg-brand/10" : "bg-card hover:bg-muted",
              ].join(" ")}
            >
              <span
                className={[
                  "text-xs transition-colors",
                  index === active ? "text-brand" : "text-muted-foreground",
                ].join(" ")}
              >
                {type.index}
              </span>
              <h3
                className={[
                  "mt-2 text-base font-medium leading-6 transition-colors",
                  index === active ? "text-brand" : "text-foreground",
                ].join(" ")}
              >
                {type.title}
              </h3>
              <p className="mt-2 text-sm leading-relaxed text-muted-foreground">
                {type.body}
              </p>
            </button>
          ))}
        </div>
        <div className="mt-4 flex min-h-[16rem] items-center overflow-visible border border-border bg-card p-5 sm:mt-5 sm:min-h-[19rem] sm:p-6">
          <div key={activeType.id} className="landing-fade-in w-full">
            {activeType.id === "slm" ? <SlmPanel /> : null}
            {activeType.id === "yaml" ? <YamlPanel /> : null}
          </div>
        </div>
      </Reveal>
    </section>
  );
}

const integrationModes: {
  id: string;
  index: string;
  title: string;
  body: string;
  file: string;
  lang: string;
  lines: CodeToken[][];
}[] = [
  {
    id: "completions",
    index: "01",
    title: "OpenAI Completions",
    body: "Swap the base URL. The SDK, tools, and streaming work unchanged.",
    file: "completions.py",
    lang: "Python",
    lines: [
      [
        { text: "import", cls: "text-muted-foreground" },
        { text: " os" },
      ],
      [{ text: "" }],
      [
        { text: "from", cls: "text-muted-foreground" },
        { text: " openai " },
        { text: "import", cls: "text-muted-foreground" },
        { text: " OpenAI" },
      ],
      [{ text: "" }],
      [{ text: "client = OpenAI(" }],
      [
        { text: "    base_url=" },
        { text: '"https://routing.dari.dev/{router_id}"', cls: "text-brand" },
        { text: "," },
      ],
      [
        { text: "    api_key=os.environ[" },
        { text: '"DARI_ROUTING_API_KEY"', cls: "text-brand" },
        { text: "]," },
      ],
      [{ text: ")" }],
      [{ text: "" }],
      [{ text: "reply = client.chat.completions.create(" }],
      [
        { text: "    model=" },
        { text: '"dari/routing"', cls: "text-brand" },
        { text: "," },
      ],
      [
        { text: "    messages=[{" },
        { text: '"role"', cls: "text-brand" },
        { text: ": " },
        { text: '"user"', cls: "text-brand" },
        { text: ", " },
        { text: '"content"', cls: "text-brand" },
        { text: ": " },
        { text: '"..."', cls: "text-brand" },
        { text: "}]," },
      ],
      [{ text: ")" }],
      [{ text: "print(reply.choices[0].message.content)" }],
    ],
  },
  {
    id: "responses",
    index: "02",
    title: "OpenAI Responses",
    body: "The Responses API routes through the same endpoint and key.",
    file: "responses.py",
    lang: "Python",
    lines: [
      [
        { text: "import", cls: "text-muted-foreground" },
        { text: " os" },
      ],
      [{ text: "" }],
      [
        { text: "from", cls: "text-muted-foreground" },
        { text: " openai " },
        { text: "import", cls: "text-muted-foreground" },
        { text: " OpenAI" },
      ],
      [{ text: "" }],
      [{ text: "client = OpenAI(" }],
      [
        { text: "    base_url=" },
        { text: '"https://routing.dari.dev/{router_id}"', cls: "text-brand" },
        { text: "," },
      ],
      [
        { text: "    api_key=os.environ[" },
        { text: '"DARI_ROUTING_API_KEY"', cls: "text-brand" },
        { text: "]," },
      ],
      [{ text: ")" }],
      [{ text: "" }],
      [{ text: "response = client.responses.create(" }],
      [
        { text: "    model=" },
        { text: '"dari/routing"', cls: "text-brand" },
        { text: "," },
      ],
      [
        { text: "    input=" },
        { text: '"review this diff before I merge"', cls: "text-brand" },
        { text: "," },
      ],
      [{ text: ")" }],
      [{ text: "print(response.output_text)" }],
    ],
  },
  {
    id: "pi",
    index: "03",
    title: "Pi",
    body: "Add Dari as a provider in Pi's models.json and every session routes.",
    file: "~/.pi/agent/models.json",
    lang: "JSON",
    lines: [
      [{ text: "{" }],
      [
        { text: '  "providers"', cls: "text-muted-foreground" },
        { text: ": {" },
      ],
      [
        { text: '    "dari"', cls: "text-muted-foreground" },
        { text: ": {" },
      ],
      [
        { text: '      "baseUrl"', cls: "text-muted-foreground" },
        { text: ": " },
        { text: '"https://routing.dari.dev/{router_id}"', cls: "text-brand" },
        { text: "," },
      ],
      [
        { text: '      "api"', cls: "text-muted-foreground" },
        { text: ": " },
        { text: '"openai-completions"', cls: "text-brand" },
        { text: "," },
      ],
      [
        { text: '      "apiKey"', cls: "text-muted-foreground" },
        { text: ": " },
        { text: '"DARI_ROUTING_API_KEY"', cls: "text-brand" },
        { text: "," },
      ],
      [
        { text: '      "models"', cls: "text-muted-foreground" },
        { text: ": [{ " },
        { text: '"id"', cls: "text-muted-foreground" },
        { text: ": " },
        { text: '"dari/routing"', cls: "text-brand" },
        { text: " }]" },
      ],
      [{ text: "    }" }],
      [{ text: "  }" }],
      [{ text: "}" }],
    ],
  },
  {
    id: "claude-code",
    index: "04",
    title: "Claude Code",
    body: "Point Claude Code's Anthropic gateway at Dari and keep its native agent loop.",
    file: "shell",
    lang: "Bash",
    lines: [
      [
        { text: "export ", cls: "text-muted-foreground" },
        { text: "DARI_ROUTING_API_KEY" },
        { text: '=\"dari_...\"', cls: "text-brand" },
      ],
      [{ text: "" }],
      [
        { text: "ANTHROPIC_BASE_URL", cls: "text-muted-foreground" },
        { text: '=\"https://routing.dari.dev/{router_id}\"', cls: "text-brand" },
        { text: " \\" },
      ],
      [
        { text: "ANTHROPIC_AUTH_TOKEN", cls: "text-muted-foreground" },
        { text: '=\"$DARI_ROUTING_API_KEY\"', cls: "text-brand" },
        { text: " \\" },
      ],
      [
        { text: "ANTHROPIC_API_KEY", cls: "text-muted-foreground" },
        { text: '=\"\"', cls: "text-brand" },
        { text: " \\" },
      ],
      [
        { text: "claude --model " },
        { text: "dari/routing", cls: "text-brand" },
      ],
    ],
  },
  {
    id: "codex",
    index: "05",
    title: "Codex",
    body: "Add Dari as a model provider and every Codex session follows your policy.",
    file: "~/.codex/dari.config.toml",
    lang: "TOML",
    lines: [
      [
        { text: "model", cls: "text-muted-foreground" },
        { text: " = " },
        { text: '"dari/routing"', cls: "text-brand" },
      ],
      [
        { text: "model_provider", cls: "text-muted-foreground" },
        { text: " = " },
        { text: '"dari"', cls: "text-brand" },
      ],
      [{ text: "" }],
      [{ text: "[model_providers.dari]" }],
      [
        { text: "name", cls: "text-muted-foreground" },
        { text: " = " },
        { text: '"Dari"', cls: "text-brand" },
      ],
      [
        { text: "base_url", cls: "text-muted-foreground" },
        { text: " = " },
        { text: '"https://routing.dari.dev/{router_id}"', cls: "text-brand" },
      ],
      [
        { text: "env_key", cls: "text-muted-foreground" },
        { text: " = " },
        { text: '"DARI_ROUTING_API_KEY"', cls: "text-brand" },
      ],
      [
        { text: "wire_api", cls: "text-muted-foreground" },
        { text: " = " },
        { text: '"responses"', cls: "text-brand" },
      ],
    ],
  },
];

function Integrations() {
  const [active, setActive] = useState(0);
  const activeMode = integrationModes[active];

  return (
    <section
      id="integrations"
      className="relative scroll-mt-14 border-t border-border px-4 py-14 sm:px-8 sm:py-20"
    >
      <SectionMarks />
      <Reveal>
        <SectionHeading kicker="Drop-In Setup">
          Same Endpoint. Any Client.
          <span className="mt-2 block text-base font-normal text-muted-foreground sm:text-lg">
            OpenAI SDKs, Claude Code, Codex, or Pi.
          </span>
        </SectionHeading>
      </Reveal>
      <Reveal delay={90}>
        <div className="mt-5 grid grid-cols-1 gap-4 sm:mt-6 lg:grid-cols-[minmax(0,22rem)_minmax(0,1fr)] lg:items-stretch">
          <div className="grid grid-cols-1 divide-y divide-border self-start border border-border">
            {integrationModes.map((mode, index) => (
              <button
                key={mode.id}
                type="button"
                onClick={() => setActive(index)}
                aria-current={index === active}
                className={[
                  "p-4 text-left transition-colors focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-brand",
                  index === active ? "bg-brand/10" : "bg-card hover:bg-muted",
                ].join(" ")}
              >
                <span
                  className={[
                    "text-xs transition-colors",
                    index === active ? "text-brand" : "text-muted-foreground",
                  ].join(" ")}
                >
                  {mode.index}
                </span>
                <h3
                  className={[
                    "mt-1.5 text-sm font-medium transition-colors",
                    index === active ? "text-brand" : "text-foreground",
                  ].join(" ")}
                >
                  {mode.title}
                </h3>
                <p className="mt-1 text-xs leading-relaxed text-muted-foreground">
                  {mode.body}
                </p>
              </button>
            ))}
          </div>
          <figure className="flex min-h-[18rem] flex-col border border-border bg-card">
            <figcaption className="flex items-center justify-between border-b border-border px-4 py-2.5">
              <span className="text-xs text-muted-foreground">
                {activeMode.file}
              </span>
              <span className="text-[10px] uppercase tracking-widest text-muted-foreground">
                {activeMode.lang}
              </span>
            </figcaption>
            <pre
              key={activeMode.id}
              className="landing-fade-in flex-1 overflow-x-auto p-4 text-xs leading-6 sm:p-5"
            >
              <code>
                {activeMode.lines.map((line, lineIndex) => (
                  <span key={lineIndex} className="block min-h-6 whitespace-pre">
                    {line.map((token, tokenIndex) => (
                      <span key={tokenIndex} className={token.cls}>
                        {token.text}
                      </span>
                    ))}
                  </span>
                ))}
              </code>
            </pre>
          </figure>
        </div>
      </Reveal>
    </section>
  );
}

const benchmarkNotes = [
  {
    index: "01",
    title: "Open-Weight Router SLM",
    body: "A small language model post-trained on agent traces predicts the right model for each step, discounted by the cost of the run.",
  },
  {
    index: "02",
    title: "Speculative Routing",
    body: "The SLM runs in parallel with the previous step's model and switches on the next step if it disagrees, so routing adds no latency.",
  },
  {
    index: "03",
    title: "Cache-Aware Switching",
    body: "Switching models mid-loop resets the prompt cache, so the router weighs cache cost before every switch.",
  },
];

function Benchmarks() {
  return (
    <section
      id="benchmarks"
      className="relative scroll-mt-14 border-t border-border px-4 py-14 sm:px-8 sm:py-20"
    >
      <SectionMarks />
      <Reveal>
        <SectionHeading kicker="Router Quality">
          Benchmarks
          <span className="mt-2 block text-base font-normal text-muted-foreground sm:text-lg">
            79.8% on Terminal-Bench 2.1 for $76 in Total Cost.
          </span>
        </SectionHeading>
      </Reveal>
      <Reveal delay={90}>
        <figure className="mt-5 border border-border bg-card sm:mt-6">
          <img
            src="/blog/dari-terminal-bench.png"
            alt="Scatter plot of accuracy versus total cost on Terminal-Bench 2.1. The Dari Router with the mini-SWE harness scores 79.8% accuracy at $76 total cost. Other model runs range from 66% to 84% accuracy at $200 to $2,060 total cost."
            loading="lazy"
            className="w-full"
          />
          <figcaption className="flex flex-col gap-1 border-t border-border px-4 py-3 sm:flex-row sm:items-baseline sm:justify-between sm:gap-4">
            <span className="text-xs text-muted-foreground">
              Dari Router with the mini-SWE harness on the full 89-task
              Terminal-Bench 2.1 suite.
            </span>
            <span className="whitespace-nowrap text-[10px] uppercase tracking-widest text-muted-foreground">
              Accuracy vs Total Cost
            </span>
          </figcaption>
        </figure>
      </Reveal>
      <Reveal delay={140}>
        <div className="mt-4 grid grid-cols-1 divide-y divide-border border border-border sm:mt-5 lg:grid-cols-3 lg:divide-x lg:divide-y-0">
          {benchmarkNotes.map((note) => (
            <div key={note.index} className="bg-card p-4 sm:p-5">
              <span className="text-xs text-muted-foreground">
                {note.index}
              </span>
              <h3 className="mt-1.5 text-sm font-medium">{note.title}</h3>
              <p className="mt-1 text-xs leading-relaxed text-muted-foreground">
                {note.body}
              </p>
            </div>
          ))}
        </div>
        <div className="mt-8 flex flex-wrap gap-3">
          <LinkButton href="/blog/auto-routing-models" variant="primary">
            Read the Benchmark Post
          </LinkButton>
        </div>
      </Reveal>
    </section>
  );
}

const pricingTiers = [
  {
    id: "free",
    title: "Free",
    price: "$0",
    per: "/mo",
    features: ["Trial Credits", "One-Off Top-Ups", "BYOK"],
    highlight: false,
    cta: { label: "Get Started", href: appHref, external: false },
  },
  {
    id: "pro",
    title: "Pro",
    price: "$200",
    per: "/mo",
    features: ["$200 Monthly Credits", "Usage Controls"],
    highlight: true,
    cta: { label: "Start Pro", href: appHref, external: false },
  },
  {
    id: "enterprise",
    title: "Enterprise",
    price: "Custom",
    per: null,
    features: [
      "Custom Credits",
      "Custom Concurrency",
      "Private Router SLM",
      "Team Support",
    ],
    highlight: false,
    cta: { label: "Book a Call", href: demoHref, external: true },
  },
];

function Pricing() {
  return (
    <section className="px-4 pb-10 pt-14 sm:px-8 sm:pb-12 sm:pt-20">
      <Reveal>
        <SectionHeading>Pricing</SectionHeading>
      </Reveal>
      <Reveal delay={90}>
        <div className="mt-6 grid grid-cols-1 divide-y divide-border border border-border sm:mt-8 lg:grid-cols-3 lg:divide-x lg:divide-y-0">
          {pricingTiers.map((tier) => (
            <div key={tier.id} className="flex flex-col bg-card p-5 sm:p-6">
              <p
                className={[
                  "text-xs uppercase tracking-widest",
                  tier.highlight ? "text-brand" : "text-muted-foreground",
                ].join(" ")}
              >
                {tier.title}
              </p>
              <p className="mt-3 flex items-baseline gap-1">
                <span className="text-3xl font-medium tracking-tight">
                  {tier.price}
                </span>
                {tier.per ? (
                  <span className="text-sm text-muted-foreground">
                    {tier.per}
                  </span>
                ) : null}
              </p>
              <ul className="mt-5 flex flex-1 flex-col gap-2 text-xs text-muted-foreground">
                {tier.features.map((feature) => (
                  <li key={feature}>
                    <span
                      aria-hidden="true"
                      className={tier.highlight ? "text-brand" : undefined}
                    >
                      +{" "}
                    </span>
                    {feature}
                  </li>
                ))}
              </ul>
              <div className="mt-8">
                <LinkButton
                  href={tier.cta.href}
                  variant="primary"
                  fullWidth
                  {...(tier.cta.external
                    ? { target: "_blank", rel: "noreferrer" }
                    : {})}
                >
                  {tier.cta.label}
                </LinkButton>
              </div>
            </div>
          ))}
        </div>
      </Reveal>
      <Reveal delay={140}>
        <div className="mt-4 flex flex-col gap-6 border border-border bg-card p-5 sm:p-8 lg:flex-row lg:items-center lg:justify-between lg:gap-12">
          <div className="max-w-2xl">
            <p className="text-xs uppercase tracking-widest text-brand">
              Enterprise
            </p>
            <h2 className="mt-3 text-2xl font-medium tracking-tight sm:text-3xl">
              Train a Router on Your Workload.
            </h2>
            <p className="mt-4 text-sm leading-relaxed text-muted-foreground">
              Dari ships with an SLM router trained on coding-agent traces. If
              your traffic has a different shape, enterprise teams can train a
              private router SLM on their own workload, evals, and constraints.
            </p>
          </div>
          <div className="lg:shrink-0">
            <LinkButton href={demoHref} target="_blank" rel="noreferrer">
              Talk To Us
            </LinkButton>
          </div>
        </div>
      </Reveal>
    </section>
  );
}

export function PricingPage() {
  return (
    <main className="min-h-screen bg-background text-foreground">
      <Nav />
      <div className="mx-auto w-full max-w-6xl border-x border-border">
        <Pricing />
      </div>
      <Footer />
    </main>
  );
}

function FAQ() {
  return (
    <section className="relative border-t border-border px-4 py-14 sm:px-8 sm:py-20">
      <SectionMarks />
      <Reveal>
        <SectionHeading kicker="FAQ">Frequently Asked Questions</SectionHeading>
      </Reveal>
      <Reveal delay={90}>
        <div className="mt-8 divide-y divide-border border border-border">
          {faqItems.map((item) => (
            <details key={item.question} className="group bg-card">
              <summary className="landing-faq-summary flex cursor-pointer list-none items-center justify-between gap-4 px-5 py-4 text-sm font-medium transition-colors hover:text-brand">
                <span>{item.question}</span>
                <span
                  aria-hidden="true"
                  className="text-base text-muted-foreground transition-transform group-open:rotate-45"
                >
                  +
                </span>
              </summary>
              <div className="px-5 pb-5 text-sm leading-relaxed text-muted-foreground">
                {item.answer}
              </div>
            </details>
          ))}
        </div>
      </Reveal>
    </section>
  );
}

function CTA() {
  return (
    <section className="relative border-t border-border px-4 py-20 text-center sm:px-8 sm:py-28">
      <SectionMarks />
      <Reveal>
        <SectionHeading kicker="Get Started">
          Bring Real Traffic. Leave With a Policy.
        </SectionHeading>
        <p className="mt-4 text-sm leading-relaxed text-muted-foreground">
          A 30-minute router audit against your actual workload.
        </p>
        <div className="mt-8 flex flex-wrap justify-center gap-3">
          <LinkButton
            href={demoHref}
            target="_blank"
            rel="noreferrer"
            variant="primary"
          >
            Book a Call
          </LinkButton>
          <LinkButton href={docsHref} target="_blank" rel="noreferrer">
            Read the Docs
          </LinkButton>
        </div>
      </Reveal>
    </section>
  );
}

export function Footer() {
  return (
    <footer className="border-t border-border">
      <div className="mx-auto flex w-full max-w-6xl flex-col gap-10 px-4 py-12 sm:flex-row sm:items-start sm:justify-between sm:px-8">
        <div className="space-y-3">
          <Logo />
          <p className="text-sm text-muted-foreground">
            The Routing Layer for AI Agents.
          </p>
        </div>
        <div className="grid w-full grid-cols-2 gap-8 text-sm sm:flex sm:w-auto sm:gap-16">
          <div className="flex flex-col gap-3">
            <p className="text-[10px] uppercase tracking-widest text-muted-foreground">
              Product
            </p>
            <FooterLink href={docsHref}>Docs</FooterLink>
            <FooterLink href="/#benchmarks" external={false}>
              Benchmarks
            </FooterLink>
            <FooterLink href="/pricing" external={false}>
              Pricing
            </FooterLink>
            <FooterLink href={appHref} external={false}>
              Log In
            </FooterLink>
            <FooterLink href={demoHref}>Book a Demo</FooterLink>
          </div>
          <div className="flex flex-col gap-3">
            <p className="text-[10px] uppercase tracking-widest text-muted-foreground">
              Connect
            </p>
            <FooterLink href="https://www.linkedin.com/company/usedari">
              LinkedIn
            </FooterLink>
            <FooterLink href="https://x.com/daridotdev">Twitter / X</FooterLink>
            <FooterLink href="mailto:avyay@dari.dev" external={false}>
              Contact Us
            </FooterLink>
          </div>
        </div>
      </div>
      <div className="border-t border-border">
        <p className="mx-auto w-full max-w-6xl px-4 py-5 text-xs text-muted-foreground sm:px-8">
          © 2026 Mupt, Inc. All rights reserved
        </p>
      </div>
    </footer>
  );
}

function FooterLink({
  href,
  children,
  external = true,
}: {
  href: string;
  children: ReactNode;
  external?: boolean;
}) {
  return (
    <a
      href={href}
      {...(external ? { target: "_blank", rel: "noreferrer" } : {})}
      className="text-muted-foreground transition-colors hover:text-foreground"
    >
      {children}
    </a>
  );
}

function Logo() {
  return (
    <a
      href="/"
      className="inline-flex items-center gap-2.5 focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-brand"
    >
      <img src="/landing/logo-mark.svg" alt="" className="h-5 w-5" />
      <span className="text-base font-bold">dari.dev</span>
    </a>
  );
}

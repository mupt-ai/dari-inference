import { useEffect, useMemo, useState } from "react";
import { Link } from "react-router-dom";

const typewriterWords = ["evals", "production feedback", "custom finetuning"];

const codeLines = [
  <>
    <span className="text-[#eeeeee]">curl</span>{" "}
    https://router.dari.dev/{"{ROUTER_ID}"}/chat/completions \
  </>,
  <>
    {"     "}<span className="text-[#77dddd]">-H</span>{" "}
    <span className="text-[#bb88ff]">&quot;Authorization: Bearer </span>
    <span className="text-[#eeeeee]">$DARI_API_KEY</span>
    <span className="text-[#bb88ff]">&quot;</span> \
  </>,
  <>
    {"     "}<span className="text-[#77dddd]">-H</span>{" "}
    <span className="text-[#bb88ff]">&quot;Content-Type: application/json&quot;</span> \
  </>,
  <>
    {"     "}<span className="text-[#77dddd]">-d</span>{" "}
    <span className="text-[#bb88ff]">&apos;{"{"}</span>
  </>,
  <span className="text-[#bb88ff]">       &quot;model&quot;: &quot;dari/router&quot;,</span>,
  <span className="text-[#bb88ff]">       &quot;messages&quot;: [</span>,
  <span className="text-[#bb88ff]">         {"{"}</span>,
  <span className="text-[#bb88ff]">           &quot;role&quot;: &quot;user&quot;,</span>,
  <span className="text-[#bb88ff]">
    {'           "content": "Extract key fields from this invoice."'}
  </span>,
  <span className="text-[#bb88ff]">         {"}"}</span>,
  <span className="text-[#bb88ff]">       ]</span>,
  <span className="text-[#bb88ff]">     {"}"}&apos;</span>,
];

const faqItems = [
  {
    question: "How do you deal with cached tokens?",
    answer:
      "When you switch models mid-session, we estimate cached tokens based on the conversation context that already existed before the switch. New tokens after the switch are counted as fresh input, while prior context may be treated as cache-eligible if the provider/model supports caching.\n\nWhen providers report cached-token usage directly, we use that. Otherwise, we apply our own estimate so usage and cost stay as accurate and fair as possible.",
  },
  {
    question: "Do I get a custom router model?",
    answer:
      "You have three options when building a router on Dari.\n\n1) Build a deterministic router based on different eval / price weights.\n\n2) Use a SLM to make routing decisions on the fly based on different instructions / evals.\n\n3) A custom router SLM / model finetuned for your enterprise. Book a call calendly.com/avyay-dari/30min to learn more about custom models.",
  },
  {
    question: "Can you handle full agent deployment with these routers?",
    answer:
      "We have the instructure to manage your full agent deployment. Book a call to learn more calendly.com/avyay-dari/30min.",
  },
];

export default function Landing() {
  const typewriterText = useTypewriter(typewriterWords);

  return (
    <main className="min-h-screen overflow-hidden bg-black text-white">
      <LandingNav />
      <Hero typewriterText={typewriterText} />
      <FeatureGrid />
      <FAQ />
      <CTA />
      <LandingFooter />
    </main>
  );
}

function LandingNav() {
  return (
    <header className="absolute left-0 right-0 top-0 z-30 px-6 py-5 sm:px-10 lg:px-12">
      <nav className="flex items-center justify-between">
        <Logo />
        <Link
          to="/login"
          className="hidden border border-white/15 bg-white/15 px-5 py-3 text-sm font-medium leading-none text-white backdrop-blur transition hover:bg-white/20 sm:inline-flex"
        >
          Get Started
        </Link>
        <Link
          to="/login"
          aria-label="Get Started"
          className="inline-flex h-11 w-11 items-center justify-center rounded-[50%] bg-white text-black sm:hidden"
        >
          <span className="space-y-1.5" aria-hidden="true">
            <span className="block h-0.5 w-5 bg-black" />
            <span className="block h-0.5 w-5 bg-black" />
            <span className="block h-0.5 w-5 bg-black" />
          </span>
        </Link>
      </nav>
    </header>
  );
}

function Hero({ typewriterText }: { typewriterText: string }) {
  return (
    <section className="relative flex min-h-[390px] items-center justify-center overflow-hidden px-5 pb-7 pt-24 sm:min-h-0 sm:pb-[60px] sm:pt-[150px]">
      <video
        className="pointer-events-none absolute inset-x-0 top-0 z-0 h-[105%] w-full object-fill opacity-50"
        src="/landing/hero-background.mp4"
        autoPlay
        muted
        loop
        playsInline
        aria-hidden="true"
      />
      <div className="relative z-10 flex w-full max-w-[1000px] flex-col items-center gap-6 text-center">
        <h1 className="max-w-[280px] text-[44px] font-medium leading-[1.16] tracking-[-0.04em] sm:max-w-none sm:text-[57px] sm:leading-[1.15]">
          The
          <br className="sm:hidden" /> Routing
          <br className="sm:hidden" /> Layer for
          <br className="sm:hidden" /> AI Agents
        </h1>
        <p className="hidden text-base leading-[1.4] text-white/80 sm:block">
          Build model routers with {typewriterText}
          <span className="ml-0.5 animate-landing-caret">|</span>
        </p>
        <div className="flex flex-col items-center gap-4 sm:flex-row sm:gap-5">
          <a
            href="https://calendly.com/avyay-dari/30min"
            target="_blank"
            rel="noreferrer"
            className="bg-white px-6 py-4 text-sm font-medium leading-none text-black transition hover:bg-white/90"
          >
            Book a Router Audit
          </a>
          <a
            href="https://docs.dari.dev"
            target="_blank"
            rel="noreferrer"
            className="border border-white/15 bg-white/15 px-6 py-4 text-sm font-medium leading-none text-white backdrop-blur transition hover:bg-white/20"
          >
            Documentation
          </a>
        </div>
      </div>
    </section>
  );
}

function FeatureGrid() {
  return (
    <section className="mx-auto w-full max-w-[1440px] px-10 pb-5 pt-10 sm:w-4/5 sm:px-10 sm:pt-5">
      <div className="mx-auto flex max-w-[1100px] flex-col gap-[30px] sm:gap-[29px]">
        <div className="grid min-h-[220px] items-center gap-12 sm:grid-cols-[1fr_1fr] lg:min-h-[327px]">
          <FeatureCopy
            title="Drop-In LLM Router"
            description="Use Dari’s OpenAI-compatible router with your existing SDK. Swap the base URL and route by cost, latency, quality, or policy."
          />
          <CodeCard />
        </div>
        <div className="grid min-h-[220px] items-center gap-12 sm:grid-cols-[1fr_1fr] lg:min-h-[329px]">
          <FeatureImage
            className="hidden sm:block"
            src="/landing/custom-routing.png"
            alt="Heuristic Flow Routing Interface"
          />
          <FeatureCopy
            title="Custom Routing Logic"
            description="Build custom routing policies, from simple heuristics to fine-tuned router SLMs."
          />
        </div>
        <div className="grid min-h-[220px] items-center gap-12 sm:grid-cols-[1fr_1fr] lg:min-h-[311px]">
          <FeatureCopy
            title="Choose Your Evals"
            description="Route based on a set of public evals (SWE-Bench, MMLU, etc.) or bring your own."
          />
          <FeatureImage
            className="hidden sm:block"
            src="/landing/evals.jpg"
            alt="Public Eval Selection Interface"
          />
        </div>
      </div>
    </section>
  );
}

function FeatureCopy({
  title,
  description,
}: {
  title: string;
  description: string;
}) {
  return (
    <div className="mx-auto flex max-w-[530px] flex-col gap-2.5 text-center">
      <h2 className="text-[28px] font-medium leading-tight tracking-[-0.04em]">
        {title}
      </h2>
      <p className="mx-auto max-w-[360px] text-sm leading-[1.4] text-white/80">
        {description}
      </p>
    </div>
  );
}

function CodeCard() {
  return (
    <div className="hidden h-full min-h-[205px] overflow-auto rounded-[15px] bg-[#161820] sm:block">
      <pre className="min-h-full min-w-[640px] p-[30px] text-left font-mono text-sm leading-[1.5] text-[#eeeeee]">
        {codeLines.map((line, index) => (
          <span key={index} className="block whitespace-pre">
            {line}
          </span>
        ))}
      </pre>
    </div>
  );
}

function FeatureImage({
  src,
  alt,
  className,
}: {
  src: string;
  alt: string;
  className?: string;
}) {
  return (
    <div className={className}>
      <img
        src={src}
        alt={alt}
        loading="lazy"
        className="h-full max-h-[329px] w-full rounded-[15px] border border-[#222222] object-cover"
      />
    </div>
  );
}

function FAQ() {
  return (
    <section className="mx-auto flex w-full max-w-[1400px] flex-col items-center gap-10 px-6 pb-5 pt-16 sm:px-8">
      <h2 className="text-center text-[36px] font-medium leading-tight tracking-[-0.04em]">
        Frequently Asked Questions
      </h2>
      <div className="w-full max-w-[700px]">
        {faqItems.map((item) => (
          <details
            key={item.question}
            className="group border-x border-t border-[#1a1a1a] bg-black last:border-b hover:bg-[#0e0e0e]"
          >
            <summary className="landing-faq-summary flex cursor-pointer list-none items-center justify-between gap-4 p-6 text-left text-base font-medium leading-[1.4] text-white">
              <span>{item.question}</span>
              <span className="text-2xl font-normal leading-none text-white/80 transition group-open:rotate-45">
                +
              </span>
            </summary>
            <p className="whitespace-pre-wrap px-6 pb-6 text-sm leading-[1.4] text-white/80">
              {item.answer}
            </p>
          </details>
        ))}
      </div>
    </section>
  );
}

function CTA() {
  return (
    <section className="relative flex min-h-[330px] items-center justify-center overflow-hidden px-5 py-24 sm:min-h-[389px] sm:py-[150px]">
      <video
        className="pointer-events-none absolute inset-x-0 top-[60px] z-0 h-full w-full object-fill opacity-50 sm:top-[60px]"
        src="/landing/cta-background.mp4"
        autoPlay
        muted
        loop
        playsInline
        aria-hidden="true"
      />
      <div className="relative z-10 flex w-full max-w-[1400px] flex-col items-center gap-10 text-center">
        <h2 className="max-w-[720px] text-[34px] font-medium leading-tight tracking-[-0.04em] sm:text-[36px]">
          Ready to build agents that make
          <em> every token count</em>?
        </h2>
        <div className="hidden flex-col gap-4 sm:flex sm:flex-row">
          <a
            href="https://calendly.com/avyay-dari/30min"
            target="_blank"
            rel="noreferrer"
            className="bg-white/15 px-5 py-4 text-sm font-semibold leading-none text-white transition hover:bg-white/20"
          >
            Book a Call
          </a>
          <a
            href="https://docs.dari.dev"
            target="_blank"
            rel="noreferrer"
            className="border border-[#222222] bg-black/15 px-5 py-4 text-sm font-semibold leading-none text-white transition hover:bg-white/10"
          >
            Documentation
          </a>
        </div>
      </div>
    </section>
  );
}

function LandingFooter() {
  return (
    <footer className="bg-black px-6 pb-8 pt-20 sm:px-12 sm:pt-28">
      <div className="mx-auto flex max-w-[1180px] flex-col gap-24 sm:flex-row sm:items-start sm:justify-between sm:gap-12">
        <div className="space-y-4">
          <Logo />
          <p className="text-sm leading-[1.4] text-white/80">
            The Production Layer for AI Agents.
          </p>
        </div>
        <div className="flex flex-col gap-5 text-sm leading-[1.4]">
          <p className="font-medium text-white">Connect</p>
          <a
            href="https://www.linkedin.com/company/usedari"
            target="_blank"
            rel="noreferrer"
            className="text-white/80 transition hover:text-white"
          >
            LinkedIn
          </a>
          <a
            href="https://x.com/daridotdev"
            target="_blank"
            rel="noreferrer"
            className="text-white/80 transition hover:text-white"
          >
            Twitter / X
          </a>
          <a
            href="mailto:avyay@dari.dev"
            className="text-white/80 transition hover:text-white"
          >
            Contact Us
          </a>
        </div>
      </div>
      <p className="mt-20 text-center text-sm leading-[1.4] text-white/80">
        © 2026 Mupt, Inc. All rights reserved
      </p>
    </footer>
  );
}

function Logo() {
  return (
    <Link to="/" className="inline-flex items-center gap-3">
      <img src="/landing/logo-mark.svg" alt="" className="h-5 w-5" />
      <span className="text-[17px] font-bold leading-[1.5]">dari.dev</span>
    </Link>
  );
}

function useTypewriter(words: string[]): string {
  const stableWords = useMemo(() => words, [words]);
  const [wordIndex, setWordIndex] = useState(0);
  const [text, setText] = useState("");
  const [deleting, setDeleting] = useState(false);

  useEffect(() => {
    const word = stableWords[wordIndex];
    const timeout = window.setTimeout(
      () => {
        if (!deleting && text.length < word.length) {
          setText(word.slice(0, text.length + 1));
          return;
        }
        if (!deleting && text.length === word.length) {
          setDeleting(true);
          return;
        }
        if (deleting && text.length > 0) {
          setText(word.slice(0, text.length - 1));
          return;
        }
        setDeleting(false);
        setWordIndex((index) => (index + 1) % stableWords.length);
      },
      deleting ? 35 : text.length === word.length ? 1200 : 55
    );

    return () => window.clearTimeout(timeout);
  }, [deleting, stableWords, text, wordIndex]);

  return text;
}

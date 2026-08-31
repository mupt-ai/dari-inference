import { useState } from "react";
import "./benchmark-candidates.css";

const benchmarks = [
  {
    id: "nextjs",
    index: "01",
    title: "Next.js Self-Bench",
    descriptor: "Pi Agent",
    image: "/benchmarks/nextjs-router.png",
    evalUrl: "https://huggingface.co/datasets/dari-ai/nextjs-selfbench",
    alt: "Accuracy versus model cost per task across clean runs on the same Pi agent harness and 47 held-out Next.js tasks. The Dari Router reaches 70.2 percent accuracy at $1.36 per task, matching GPT-5.6-sol at $3.91 per task.",
    status: "Router Measured",
    headline: "−65.2%",
    kicker: "Lower Cost",
    takeaway: "Same 70.2% accuracy as GPT-5.6-sol at 65.2% lower cost per task.",
  },
  {
    id: "snowflake",
    index: "02",
    title: "Snowflake Data-Eng-Bench",
    descriptor: "Pi Agent",
    image: "/benchmarks/snowflake-data-eng.png",
    evalUrl: "https://github.com/Snowflake-Labs/data-eng-bench",
    alt: "Accuracy versus model cost per task on Snowflake Data-Eng-Bench. The Dari Router reaches 68 percent accuracy at 91 cents per task, ahead of the plotted direct-model runs.",
    status: "Router Measured",
    headline: "+3.0%",
    kicker: "Higher Accuracy",
    takeaway: "3.0 points more accurate than GPT-5.6-sol while costing 24.3% less per task.",
  },
  {
    id: "selfbench",
    index: "03",
    title: "Self-Bench Your Repo",
    descriptor: "Private Eval",
    image: null,
    evalUrl: "https://github.com/mupt-ai/self-bench",
    alt: "",
    status: "Self-Bench",
    headline: "~40%",
    kicker: "Savings At Similar Performance",
    takeaway: "Turn completed changes from your repository into private, held-out evaluations and measure Dari against your current setup."
  },
] as const;

type Benchmark = (typeof benchmarks)[number];

function Chart({ benchmark }: { benchmark: Benchmark }) {
  if (!benchmark.image) {
    return (
      <div className="self-bench-preview" aria-label="Self-Bench Process">
        <p className="eyebrow">Prove ROI On Your Workload</p>
        <h3>Your Repository. Real Changes. Held-Out Tests.</h3>
        <div className="self-bench-steps" aria-hidden="true">
          <span><b>01</b>Find Completed Changes</span>
          <i>→</i>
          <span><b>02</b>Build Private Evals</span>
          <i>→</i>
          <span><b>03</b>Compare Cost + Quality</span>
        </div>
        <p>SelfBench builds private coding-agent evaluations from completed GitHub changes, then measures Dari against the setup you use today.</p>
      </div>
    );
  }

  return (
    <a
      className="candidate-chart"
      href={benchmark.image}
      target="_blank"
      rel="noreferrer"
      aria-label={`Open ${benchmark.title} Chart At Full Size`}
      title="Open Chart At Full Size"
    >
      <img src={benchmark.image} alt={benchmark.alt} />
    </a>
  );
}

export default function BenchmarkCandidates() {
  const [activeId, setActiveId] = useState<Benchmark["id"]>("nextjs");
  const active = benchmarks.find((benchmark) => benchmark.id === activeId) ?? benchmarks[0];

  return (
    <section className="candidate-page" id="benchmarks" aria-label="Benchmark Results">
      <div className="candidate-stage page-shell">
        <p className="eyebrow">Repository Benchmarks</p>
        <h2>Measured Where Agents Actually Work.</h2>
        <p className="benchmark-index-subtitle">Real repository tasks, measured on the same Pi agent harness.</p>

        <div className="benchmark-tabs" aria-label="Choose A Benchmark">
          {benchmarks.map((benchmark) => (
            <button
              key={benchmark.id}
              type="button"
              aria-pressed={benchmark.id === active.id}
              onClick={() => setActiveId(benchmark.id)}
            >
              <span>{benchmark.index}</span>
              {benchmark.title}
            </button>
          ))}
        </div>

        <div className="benchmark-takeover">
          <div className="benchmark-takeover-copy">
            <span>{active.status}</span>
            <strong>{active.headline}</strong>
            <h3>{active.kicker}</h3>
            <p>{active.takeaway}</p>
            <a href={active.evalUrl} target="_blank" rel="noreferrer">
              {active.id === "selfbench" ? (
                <>
                  <svg viewBox="0 0 24 24" aria-hidden="true">
                    <path fill="currentColor" d="M12 .7a11.5 11.5 0 0 0-3.64 22.4c.58.11.79-.25.79-.56v-2.24c-3.22.7-3.9-1.37-3.9-1.37-.52-1.34-1.28-1.69-1.28-1.69-1.05-.71.08-.7.08-.7 1.16.08 1.77 1.19 1.77 1.19 1.03 1.77 2.7 1.26 3.36.96.1-.75.4-1.26.73-1.55-2.57-.29-5.27-1.28-5.27-5.69 0-1.26.45-2.28 1.19-3.09-.12-.29-.52-1.46.11-3.05 0 0 .97-.31 3.16 1.18a10.96 10.96 0 0 1 5.76 0c2.2-1.49 3.16-1.18 3.16-1.18.63 1.59.23 2.76.11 3.05.74.81 1.19 1.83 1.19 3.09 0 4.42-2.71 5.39-5.29 5.68.42.36.78 1.06.78 2.14v3.17c0 .31.21.68.8.56A11.5 11.5 0 0 0 12 .7Z" />
                  </svg>
                  Run Self-Bench ↗
                </>
              ) : "View Eval ↗"}
            </a>
          </div>
          <Chart benchmark={active} />
        </div>
      </div>
    </section>
  );
}

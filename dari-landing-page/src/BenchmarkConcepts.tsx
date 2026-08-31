import { useState, type ReactNode } from "react";

import { Nav } from "./App";
import "./benchmark-concepts.css";

type Bench = {
  id: "nextjs" | "vite" | "snowflake";
  short: string;
  title: string;
  tasks: number;
  image: string;
  evalUrl: string;
  routerAccuracy?: string;
  routerCost?: string;
  baselineAccuracy?: string;
  baselineCost?: string;
  headline: string;
  kicker: string;
  takeaway: string;
  status: "measured" | "pending";
};

const benches: Bench[] = [
  {
    id: "nextjs",
    short: "Next.js",
    title: "Next.js Self-Bench",
    tasks: 47,
    image: "/benchmarks/nextjs-router.png",
    evalUrl: "https://huggingface.co/datasets/dari-ai/nextjs-selfbench",
    routerAccuracy: "70.2%",
    routerCost: "$1.36",
    baselineAccuracy: "70.2%",
    baselineCost: "$3.91",
    headline: "65.2%",
    kicker: "Lower Cost",
    takeaway: "Same 70.2% accuracy as GPT-5.6-sol at 65.2% lower cost per task.",
    status: "measured",
  },
  {
    id: "vite",
    short: "Vite",
    title: "Vite Self-Bench",
    tasks: 27,
    image: "/benchmarks/vite-direct-model-pareto.png",
    evalUrl: "https://huggingface.co/datasets/dari-ai/vite-selfbench",
    headline: "Pending",
    kicker: "Router Run",
    takeaway: "Direct-model Pareto results are available. The Dari Router run is still pending.",
    status: "pending",
  },
  {
    id: "snowflake",
    short: "Snowflake",
    title: "Snowflake Data-Eng-Bench",
    tasks: 103,
    image: "/benchmarks/snowflake-data-eng.png",
    evalUrl: "https://github.com/Snowflake-Labs/data-eng-bench",
    routerAccuracy: "68.0%",
    routerCost: "$0.91",
    baselineAccuracy: "65.0%",
    baselineCost: "$1.20",
    headline: "+3.0%",
    kicker: "Higher Accuracy",
    takeaway: "3.0 points more accurate than GPT-5.6-sol while costing 24.3% less per task.",
    status: "measured",
  },
];

function useBench() {
  const [id, setId] = useState<Bench["id"]>("nextjs");
  return {
    bench: benches.find((item) => item.id === id) ?? benches[0],
    setId,
  };
}

function Tabs({ bench, setId, className = "" }: ReturnType<typeof useBench> & { className?: string }) {
  return (
    <div className={`concept-tabs ${className}`} aria-label="Choose A Benchmark">
      {benches.map((item, index) => (
        <button key={item.id} type="button" aria-pressed={item.id === bench.id} onClick={() => setId(item.id)}>
          <span>0{index + 1}</span>{item.short}
        </button>
      ))}
    </div>
  );
}

function Chart({ bench, compact = false }: { bench: Bench; compact?: boolean }) {
  return (
    <a className={`concept-chart ${compact ? "is-compact" : ""}`} href={bench.image} target="_blank" rel="noreferrer">
      <img src={bench.image} alt={`${bench.title} accuracy versus cost chart`} loading="lazy" />
    </a>
  );
}

function Meta({ bench }: { bench: Bench }) {
  return <span className={bench.status === "pending" ? "pending" : "measured"}>{bench.status === "pending" ? "Router Run Pending" : "Router Measured"}</span>;
}

function Concept({ number, name, children }: { number: string; name: string; children: ReactNode }) {
  return (
    <section className="concept-example">
      <header className="concept-label"><span>{number}</span><h2>{name}</h2></header>
      {children}
    </section>
  );
}

function ResultStrip() {
  const state = useBench();
  const { bench } = state;
  return <Concept number="01" name="Result Strip">
    <Tabs {...state} />
    <div className="result-strip-frame">
      <Chart bench={bench} />
      <div className="result-strip-stats">
        <div><small>Router Accuracy</small><strong>{bench.routerAccuracy ?? "—"}</strong></div>
        <div><small>Router Cost / Task</small><strong>{bench.routerCost ?? "—"}</strong></div>
        <div className={bench.status}><small>{bench.kicker}</small><strong>{bench.headline}</strong><p>{bench.takeaway}</p></div>
      </div>
    </div>
  </Concept>;
}

function HeadlineTakeover() {
  const state = useBench();
  const { bench } = state;
  return <Concept number="02" name="Headline Takeover">
    <Tabs {...state} className="tabs-line" />
    <div className="headline-takeover">
      <div className={`takeover-copy ${bench.status}`}><Meta bench={bench} /><strong>{bench.headline}</strong><h3>{bench.kicker}</h3><p>{bench.takeaway}</p><a href={bench.evalUrl}>View Eval ↗</a></div>
      <Chart bench={bench} />
    </div>
  </Concept>;
}

function AnnotationBar() {
  const state = useBench();
  const { bench } = state;
  return <Concept number="03" name="Annotation Bar">
    <div className="annotation-frame">
      <div className="annotation-readout"><span>{bench.title} · {bench.tasks} Tasks</span><strong className={bench.status}>{bench.takeaway}</strong></div>
      <Chart bench={bench} />
      <div className="annotation-footer"><Tabs {...state} /><div className="annotation-links"><a href="https://huggingface.co/datasets/dari-ai/nextjs-selfbench" target="_blank" rel="noreferrer">Want To Eval Your Own Repo? Run A Self-Bench ↗</a><a href={bench.evalUrl} target="_blank" rel="noreferrer">View Eval ↗</a></div></div>
    </div>
  </Concept>;
}

function MetricRail() {
  const state = useBench();
  const { bench } = state;
  return <Concept number="04" name="Metric Rail">
    <Tabs {...state} className="tabs-block" />
    <Chart bench={bench} />
    <div className="metric-rail">
      <div><small>Router</small><strong>{bench.routerAccuracy ?? "—"} · {bench.routerCost ?? "—"}</strong></div>
      <div><small>GPT-5.6-sol</small><strong>{bench.baselineAccuracy ?? "Direct Models"} · {bench.baselineCost ?? "Only"}</strong></div>
      <div className={bench.status}><small>Readout</small><strong>{bench.takeaway}</strong></div>
    </div>
  </Concept>;
}

function Editorial() {
  const state = useBench();
  const { bench } = state;
  return <Concept number="05" name="Editorial Readout">
    <div className="editorial-heading"><div><p className="eyebrow">Repository Benchmarks</p><h3>{bench.takeaway}</h3></div><Tabs {...state} /></div>
    <Chart bench={bench} />
    <div className="editorial-foot"><span>{bench.title} · Pi Agent · {bench.tasks} Tasks</span><a href={bench.evalUrl}>View Eval ↗</a></div>
  </Concept>;
}

function FrontierTape() {
  const state = useBench();
  const { bench } = state;
  return <Concept number="06" name="Frontier Tape">
    <div className="frontier-tape">
      {benches.map((item) => (
        <button key={item.id} type="button" aria-pressed={item.id === bench.id} onClick={() => state.setId(item.id)}>
          <span>{item.short}</span><i><b style={{ width: item.status === "pending" ? "18%" : item.id === "nextjs" ? "65.2%" : "24.3%" }} /></i>
          <strong>{item.status === "pending" ? "Pending" : item.id === "nextjs" ? "−65.2% Cost" : "−24.3% Cost"}</strong>
        </button>
      ))}
    </div>
    <div className="tape-detail"><div><Meta bench={bench} /><h3>{bench.takeaway}</h3><p>{bench.routerAccuracy ? `Dari Router ${bench.routerAccuracy} @ ${bench.routerCost}` : "Direct-model Pareto shown"}</p></div><Chart bench={bench} compact /></div>
  </Concept>;
}

function DeltaRuler() {
  const state = useBench();
  const { bench } = state;
  return <Concept number="07" name="Delta Ruler">
    <div className="delta-ruler">
      {benches.map((item) => {
        const active = item.id === bench.id;
        return <button key={item.id} type="button" aria-pressed={active} onClick={() => state.setId(item.id)}>
          <span>{item.title}</span>
          <i className={item.status}><b style={{ width: item.id === "nextjs" ? "65.2%" : item.id === "snowflake" ? "24.3%" : "4%" }} /></i>
          <strong>{item.status === "pending" ? "Router Run Pending" : item.id === "nextjs" ? "Same Accuracy · 65.2% Cheaper" : "+3.0 pp · 24.3% Cheaper"}</strong>
        </button>;
      })}
    </div>
    <div className="ruler-chart"><Chart bench={bench} compact /></div>
  </Concept>;
}

function LedgerReveal() {
  const state = useBench();
  const { bench } = state;
  return <Concept number="08" name="Benchmark Ledger">
    <div className="ledger" role="table" aria-label="Benchmark Results">
      <div className="ledger-head" role="row"><span>Benchmark</span><span>Router</span><span>Baseline</span><span>Result</span></div>
      {benches.map((item) => <button key={item.id} role="row" type="button" aria-pressed={item.id === bench.id} onClick={() => state.setId(item.id)}>
        <span>{item.title}</span><span>{item.routerAccuracy ? `${item.routerAccuracy} · ${item.routerCost}` : "—"}</span><span>{item.baselineAccuracy ? `${item.baselineAccuracy} · ${item.baselineCost}` : "Direct Models"}</span><strong className={item.status}>{item.status === "pending" ? "Pending" : item.id === "nextjs" ? "−65.2% Cost" : "+3.0 pp"}</strong>
      </button>)}
      <div className="ledger-reveal"><Chart bench={bench} compact /><p>{bench.takeaway}</p></div>
    </div>
  </Concept>;
}

function GhostBenchmarks() {
  const state = useBench();
  const { bench } = state;
  return <Concept number="09" name="Hero With Ghosts">
    <div className="ghost-layout">
      <div className="ghost-hero"><div className={`ghost-callout ${bench.status}`}><strong>{bench.headline}</strong><span>{bench.kicker}</span><p>{bench.takeaway}</p></div><Chart bench={bench} /></div>
      <div className="ghost-list">{benches.filter(item => item.id !== bench.id).map(item => <button key={item.id} type="button" onClick={() => state.setId(item.id)}><img src={item.image} alt="" loading="lazy" /><span>{item.short}</span></button>)}</div>
    </div>
  </Concept>;
}

function VerdictPanel() {
  const state = useBench();
  const { bench } = state;
  return <Concept number="10" name="Verdict Panel">
    <div className="verdict-panel">
      <div className="verdict-selector"><Tabs {...state} /><div className={`verdict ${bench.status}`}><span>Selected Result</span><strong>{bench.headline}</strong><h3>{bench.kicker}</h3><p>{bench.takeaway}</p></div></div>
      <div className="verdict-evidence"><div className="verdict-bars"><span>Accuracy</span><i><b style={{ width: bench.routerAccuracy ?? "0%" }} /></i><small>{bench.routerAccuracy ?? "Pending"}</small><span>Cost / Task</span><i><b style={{ width: bench.id === "nextjs" ? "35%" : bench.id === "snowflake" ? "76%" : "0%" }} /></i><small>{bench.routerCost ?? "Pending"}</small></div><Chart bench={bench} compact /></div>
    </div>
  </Concept>;
}

export default function BenchmarkConcepts() {
  return <><Nav /><main className="concepts-page"><header className="concepts-intro page-shell"><p className="eyebrow">Benchmark Result Concepts</p><h1>Ten Ways To Make The Result Obvious.</h1><p>Select benchmarks inside each treatment. Next.js and Snowflake use measured Router results; Vite is explicitly pending.</p></header><div className="concepts-list page-shell"><ResultStrip /><HeadlineTakeover /><AnnotationBar /><MetricRail /><Editorial /><FrontierTape /><DeltaRuler /><LedgerReveal /><GhostBenchmarks /><VerdictPanel /></div></main></>;
}

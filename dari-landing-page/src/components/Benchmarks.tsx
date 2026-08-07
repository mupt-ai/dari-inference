import {
  LinkButton,
  Reveal,
  SectionHeading,
  SectionMarks,
} from "./LandingPrimitives";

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

export function Benchmarks() {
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
            alt="Scatter plot of accuracy versus total cost on Terminal-Bench 2.1. The dari.dev Router with the mini-SWE harness scores 79.8% accuracy at $76 total cost. Other model runs range from 66% to 84% accuracy at $200 to $2,060 total cost."
            loading="lazy"
            className="w-full"
          />
          <figcaption className="flex flex-col gap-1 border-t border-border px-4 py-3 sm:flex-row sm:items-baseline sm:justify-between sm:gap-4">
            <span className="text-xs text-muted-foreground">
              dari.dev Router with the mini-SWE harness on the full 89-task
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

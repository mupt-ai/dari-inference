It's model routing week! It has felt like there's been a new routing model every day.

Understandably so - token costs are skyrocketing, ROI is unclear, and it's pretty obvious that you don't need frontier level intelligence for most tasks. I mean, do you *really* need someone who can find a counterexample to a 70-year-old unsolved problem to write your commit messages? Probably not.

Unlike the field, we built a [state-of-the-art, open-weight](https://huggingface.co/dari-ai/router-slm) router system purpose-built for agents. For reference, here are some of the benchmarks we've run - we will share more benchmarks over time.

# Benchmark Results

![Dari Router accuracy versus total cost on Terminal-Bench 2.1, full 89-task suite](/blog/dari-terminal-bench.png)

## Implementation Details

There are a lot of small details that go into making a router work well - here are some of those details we're focusing on.

### Why an SLM?

For our router, we decided that an SLM (small language model) makes the most sense. To properly route, we need **full context** about the conversation. We post-train our SLM to predict the right model to route to based on a truncated version of the conversation, discounted by cost of the run.

### But... the cache!

The cache is the single-most important aspect to reducing model cost. Just as an anecdote - GPT 5.6-sol costs

> Uncached $5.00/M
>
> Cache Writes $6.25/M
>
> Cache Reads $0.50/M

GLM 5.2 costs

> Uncached $1.40/M
>
> Cache Reads $0.14/M

Switching your model in the middle of an agent loop from GPT 5.6-sol to GLM 5.2 may not make sense - there is a tradeoff. We built a tool to visualize when switching makes sense https://dari.dev/cache-cost-curve/.

When giving the routing model options,

### How is there no SLM overhead?

A common concern about using an SLM as a routing model is the overhead of running an SLM before the model you run. It seems obvious that we need the following order of operations.

    User Query > SLM Query > Delegate to LLM

To get around this, we use a concept we call **speculative routing**: on every step, request a result from the SLM + use the LLM result from the previous step in parallel. If the SLM disagrees, we switch the model on the next step of the agent loop. We post-train our SLM within this harness, and although it is potentially lossy, we have seen little to no degradation in our experiments.

This means our SLM is not a bottleneck.

## Routing A Run, Not A Prompt

Most model-routing benchmarks treat every request as an isolated decision. A prompt arrives, the router picks a model, and the result is scored. Agents do not work like that. They operate across a sequence of turns, tool calls, observations, and intermediate decisions. Each turn changes the context for the next one.

A coding agent might begin by locating a file, move on to understanding a subsystem, make a small edit, run tests, inspect a failure, and then revise its approach. Those steps do not all need the same level of intelligence. Searching for a filename and designing a migration are different jobs, even when they happen in the same run.

This creates an opportunity to route each step. It also creates three constraints that a useful router has to handle together: the difficulty of the current task, the cost of the model, and the state of the prompt cache. Optimizing only one of them can make the overall run worse.

A router for agents therefore needs to answer a more useful question than “Which model is best for this prompt?” It needs to ask: **Which model gives this run the best chance of succeeding from here, at the lowest total cost?**

## What The Benchmark Measures

The benchmark chart plots accuracy against total cost across the full 89-task Terminal-Bench 2.1 suite. The result we care about is not accuracy or cost in isolation. It is the position on both axes.

A router that saves money by sending every request to the cheapest model is easy to build, but it is not useful if the agent stops completing tasks. A router that sends everything to the strongest model may perform well, but it has not solved the cost problem. A useful router has to spend more when a step demands it and save money when additional capability is unlikely to change the outcome.

## Cache-Aware Routing Over A Full Run

Per-token prices do not tell you the full cost of a model switch. Once an agent has accumulated a long context, much of that context may be cheap to reuse on the active model. Moving to a model with a lower uncached input price can still cost more if the new model has to process that context again.

The tradeoff changes as the run progresses. Early in a run, switching may be inexpensive because there is little context to move. Later, the accumulated cache can make staying on the current model more economical. The expected number of remaining steps matters too: rebuilding a cache can pay off over a long run, but not necessarily when the agent is nearly done.

This is why the router has to evaluate the cost of the run rather than rank models by their headline prices. The [cache cost curve](https://dari.dev/cache-cost-curve/) shows the point at which a switch begins to save money under different context and pricing assumptions.

## Why Open Weights Matter

The router weights are [available on Hugging Face](https://huggingface.co/dari-ai/router-slm). Routing policy should not have to be a black box. Teams should be able to inspect the model, run it, benchmark it against their own traffic, and understand the component choosing where their requests go.

Open weights also make results easier to reproduce. Routing performance depends on the candidate models, their prices, the agent harness, and the evaluation suite. Publishing the router makes it possible to test those assumptions directly instead of relying only on an aggregate claim.

## What Comes Next

Model routing is not about finding one universally best model. It is about matching capability to the work in front of the agent while accounting for the state of the whole run. That means understanding context, pricing, caches, and sequential decisions—not simply classifying prompts as “easy” or “hard.”

We are starting with coding agents because they make the problem concrete: long trajectories, expensive context, measurable outcomes, and tasks whose difficulty changes from step to step. We will keep sharing benchmarks and implementation details as the router develops.

The frontier model should be available when the task needs it. It just should not be the default price for every step.

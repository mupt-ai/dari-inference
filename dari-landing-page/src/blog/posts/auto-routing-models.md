It's model routing week! It has felt like there's been a new routing model every day.

Understandably so - token costs are skyrocketing, ROI is unclear, and it's pretty obvious that you don't need frontier level intelligence for most tasks. I mean, do you *really* need someone who can find a counterexample to a 70-year-old unsolved problem to write your commit messages? Probably not.

Unlike the field, we built a [state-of-the-art, open-weight](https://huggingface.co/dari-ai/router-slm) router system purpose-built for agents. For reference, here are some of the benchmarks we've run - we will share more benchmarks over time.

# Benchmark Results

![dari.dev Router accuracy versus total cost on Terminal-Bench 2.1, full 89-task suite](/blog/dari-terminal-bench.png)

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

When giving the routing model options, we include cache-aware cost estimates, not just each model's price per million tokens. These account for the current conversation, which models have a warm cache, and the cost of continuing the agent loop over several possible lengths. A model that's cheaper on paper can be more expensive to switch to if it has to process the entire conversation uncached. The question isn't just "which model is cheaper?" - it's "will the savings over the next few turns make up for the cost of switching?"

### How is there no SLM overhead?

A common concern about using an SLM as a routing model is the overhead of running an SLM before the model you run. It seems obvious that we need the following order of operations.

    User Query > SLM Query > Delegate to LLM

To get around this, we use a concept we call **speculative routing**: on every step, request a result from the SLM + use the LLM result from the previous step in parallel. If the SLM disagrees, we switch the model on the next step of the agent loop. We post-train our SLM within this harness, and although it is potentially lossy, we have seen little to no degradation in our experiments.

This means our SLM is not a bottleneck.

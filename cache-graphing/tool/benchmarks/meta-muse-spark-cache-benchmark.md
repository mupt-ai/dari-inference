# Meta Muse Spark Cache Benchmark Run

Local Muse Spark 1.1 benchmark used to choose a rough calculator hit-rate default.

Run shape:

- Provider: Meta Model API through Pi's OpenAI-compatible completions adapter
- Model: `muse-spark-1.1`
- Sessions: 25 isolated Pi agents in five batches of five
- Turns: three per agent, with a large identical leading system prefix and varied fictional tasks
- Thinking: `minimal`
- Tools, extensions, skills, and context files: disabled
- Successful measured requests: 75
- Prompt tokens: 1,769,735 total, including 1,656,407 reported as cached

## Summary

| Request Group | Requests | Cache Reads | Request Hit Rate | Token-Weighted Cached Fraction |
| --- | ---: | ---: | ---: | ---: |
| Independent first turns | 25 | 23 | 92% | 91.2% |
| Follow-up turns | 50 | 48 | 96% | 94.8% |
| All clean requests | 75 | 71 | 94.7% | 93.6% |

The calculator uses the `96%` follow-up request hit rate because it applies its cache prior only after a conversation has produced a reusable prefix. First-turn switch requests remain explicitly cold.

## Notes

- Four clean requests were full misses, including two first turns and two third turns. Meta caching was automatic but not guaranteed.
- Two initial harmless fictional prompts were rejected by Meta's content filter and cost zero. Both affected three-turn sessions were rerun cleanly; the table contains only the final 75 successful requests.
- Clean-run cost was `$0.5271028`. Applying uncached input pricing to the same prompt tokens would have produced an estimated `$2.3491505`, including the same output cost.
- These observations came from large, stable prompts at one thinking level and one short run cadence. They are a workload-specific prior, not a provider commitment or evidence for undocumented minimum, rounding, retention, or affinity rules.

# Glossary

## General

### Coding agent

A model-driven program that receives a task, calls filesystem and shell tools,
and updates a repository over a sequence of model turns.

### LLM router

A policy that chooses a model config for an agent handoff based on the visible
conversation, tools, and model metadata. In this project, the chosen model owns
the remaining trajectory suffix; it is not switched out again on the next turn.

### JSONL

A text format containing one complete JSON object per line. Collection uses it
for appendable event logs and row-oriented result tables.

### Thinking level

The reasoning-effort setting attached to a model config. Supported names are
`off`, `minimal`, `low`, `medium`, `high`, and `xhigh`; provider support varies.

### LLM-call boundary

The point immediately before the agent sends its current system prompt,
conversation, and tool definitions to a model. Router decisions and snapshots
are indexed at these boundaries.

### Prompt-cache reuse

A provider optimization that can reuse computation for an unchanged prompt
prefix across later calls from the same trajectory owner. Cache entries are
provider-side transient state and are not part of a saved sandbox snapshot.

## Collection

### Agent turn

One model call followed by its tool calls and state write. A snapshot is taken
after each completed turn, so the state immediately before the next turn can be
restored.

### Trajectory

One attempt to solve a task from a starting snapshot until the agent stops,
hits a limit, or encounters an error. The verifier runs against the final
snapshot of a completed trajectory.

### Baseline

The trajectory produced by the designated best model. Its pre-turn snapshots
become the starting points for candidate forks.

### Fork

A trajectory restored from the snapshot immediately before a selected baseline
turn. One candidate model takes over from that point. A fork is also called a
branch when discussing `paths.jsonl`.

### Suffix-owner policy

The fork policy used by this project. Once a candidate takes over at a decision
point, it owns every remaining turn until the trajectory ends or reaches the
turn limit. The collector does not switch models again inside that suffix.

### Model config

A `(provider, model, thinkingLevel)` combination, such as
`fireworks/glm-5p2:high`. Different thinking levels of the same underlying model
are distinct configs.

### Candidate

One model config’s evaluated suffix from a decision point, linked to its
trajectory in `paths.jsonl`.

### Decision

One row in `decisions.jsonl`, representing a router handoff point at a baseline
agent-turn boundary. It references the baseline transcript context, one path per
candidate, and a derived label.

### Raw sandbox-turn context

The compressed JSON artifact containing the exact normalized system prompt,
message history, tool definitions, model, and snapshot references supplied for
one agent turn. It deliberately excludes candidate outcomes and router labels.

### Authoritative verifier result

A boolean `test.passed` value produced by the recognized grader for a completed
path. Timeouts, execution errors, unparsed output, and model failures are not
authoritative failures; they remain unresolved.

### Usable decision

A decision with `labelStatus: "usable"`. At least one candidate passed, so the
row has a preferred model that can supervise training.

### All-failed decision

A decision with `labelStatus: "all_failed"`. Every candidate has an
authoritative failing verifier outcome.

### Incomplete decision

A decision whose candidates or outcomes are not sufficient to prove either a
passing label or that all candidates failed. Missing candidates, model errors,
and verifier errors can cause this state.

## Tasks and runtimes

### Task bundle

A directory containing the minimal executable task contract: a manifest,
repository checkout, agent prompt, verifier script, and runtime image reference.

### Task bundle manifest

`task-bundle.json`. A provider-independent JSON file that names the bundle’s
repository, prompt, verifier, container image, and sandbox workdir.

### Runtime image

The container image named by `runtime.image`. It must already contain the
dependencies needed by the task and its verifier.

### Runtime workdir

The absolute sandbox path in `runtime.workdir` where the task repository is
uploaded and where the agent works.

### Verifier

The judge-only script named by `verifyFile`. It is kept outside the mutable
repository and installed only for final grading. SWE-bench bundles use the
official benchmark eval script.

## Router datasets

### Candidate preference order

The order model configs are passed to collection and dataset commands. The
preferred SFT label is the first passing config in this order. The tool does not
infer an objective strength ranking: users normally order by estimated cost and
may use latency or reliability to break ties.

### Offered models

The model configs shown in one training prompt. An SFT exporter may sample a
subset of the configs selected on the command line.

### Subset variant

A training row rendered from a decision with a sampled offered-model subset. It
must contain at least one passing candidate, and its label is recomputed within
that subset.

### Router label

The model config used as a training target. For SFT it is the first passing
config in the configured candidate preference order.

### Relabeling

Recomputing a decision’s label after model filtering or subset sampling. A row
is dropped if none of the remaining offered candidates passed.

### Eval metadata

Static 0–1 benchmark scores for model configs, rendered into router prompts as
input features. These scores are not per-decision outcomes and do not determine
the training label. An Artificial Analysis slug is the service’s stable string
identifier for a model whose scores should be imported.

### Transcript prefix

The complete visible conversation up to a router decision point, loaded from
the compressed raw context referenced by that decision.

### Training row

One router example. An SFT row contains system and user prompts followed by the
target model config as an assistant JSON completion. A policy row contains the
prompt plus observed candidate outcomes instead.

### Hard row

A row whose correct choice is not the first offered model. This is the slice
that an always-first router gets wrong.

### Forced row

A policy-training row where no candidate has an observed pass. Policy export
retains it so cost-aware fallback behavior can be measured; standard SFT export
drops all-failed decisions.

### Policy row

A full-trace router prompt paired with candidate attempts, pass counts, pass
rates, and cost rungs. A cost rung is the candidate’s one-indexed position in
the configured preference order. Policy rows are the input to preference
construction.

### Action head

A linear classifier over the frozen final hidden state—the model’s numeric
representation after the last prompt token. Each output **logit**, or unscaled
numeric score, corresponds to one model config in a fixed action vocabulary.

### DPO preference

A weighted chosen/rejected model pair derived from observed success,
reliability, and cost. The DPO action-head trainer balances these preferences by
decision rather than treating every pair as an independent example.

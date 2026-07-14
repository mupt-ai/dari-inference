# Router datasets and training

Collection produces evidence; dataset export turns that evidence into examples a
router can learn from. The standard path is supervised fine-tuning (SFT): each
usable decision becomes one or more prompts whose target is the first passing
model in the configured preference order. An advanced policy path uses repeated
verifier outcomes to
build weighted preferences for a separate action head.

Use a multi-task run for either path. Train/validation splitting happens by task,
not by decision, so a one-task quick-start run cannot provide a meaningful held-
out split.

## Prepare model eval metadata

Router prompts include static benchmark scores for the offered model configs.
These scores are input features, not per-decision outcomes. Keeping them separate
from verifier labels avoids leaking the answer into the prompt.

The repository includes `evals/config_sources.sample.json`, which maps model
config IDs to [Artificial Analysis](https://artificialanalysis.ai/) slugs, and
`evals/evals.aa.json`, a generated score file. To refresh or customize the
scores, first list metrics available for
every mapped config:

```bash
AA_API_KEY="..." bun evals/fetch_evals.ts list \
  --configs evals/config_sources.sample.json
```

Then write the eval file:

```bash
AA_API_KEY="..." bun evals/fetch_evals.ts \
  --configs evals/config_sources.sample.json \
  --out evals/evals.aa.json
```

Use `--metrics key-a,key-b` to retain specific fully covered metrics. For a
reproducible offline refresh, pass a cached API response with
`--input aa-models.json` instead of `AA_API_KEY`.

Every model config passed to a dataset builder must have scores in the eval
file. Thinking levels are part of model identity, so `model:high` and
`model:xhigh` need separate mappings. An eval file contains a `metrics` array;
each metric has a key, a plain-language description, and a `scores` object keyed
by model config. Scores must be 0–1 values where higher is better. A metric is
**fully covered** when every selected config has a score.

Exported prompts identify each sampled metric and show every offered model’s
score. For a score `p` and benchmark size `n`, the exporter draws from a normal
distribution with standard deviation `sqrt(p(1-p)/n)`, clamps the draw to 2.5
standard deviations and then to `0.01..0.99`, and rounds to three decimals. The
seeded random generator makes the result reproducible. When a metric does not
provide `n`, the exporter assumes `200`.

## Export an SFT dataset

Pass the completed baseline/fork run, candidate configs in the same preference
order used for collection, and the eval metadata:

```bash
bun run dataset:router-sft -- \
  --run-dir runs/swebench-first100 \
  --models fireworks/deepseek-v4-flash:high,fireworks/glm-5p2:high,fireworks/deepseek-v4-pro:high \
  --evals evals/evals.aa.json \
  --hard-oversample 2 \
  --out-dir runs/swebench-first100/router-sft
```

The exporter reads the labels already derived in `decisions.jsonl` and loads
each decision’s compressed baseline context. It drops incomplete or all-failed
labels, missing contexts, and decisions with no passing candidate among
`--models`.

For every surviving decision, the exporter samples offered-model subsets and
eval-metric subsets. The label is recomputed relative to the models offered in
that row. Random choices are deterministic under `--seed`, which defaults to
`7`.

The output directory contains:

- `train.jsonl`, containing chat `messages` plus row metadata;
- `val.jsonl`, held out by task rather than by turn; and
- `stats.json`, recording source options, dropped decisions, split sizes, hard
  rows, and label histograms.

Each SFT row has this three-message contract:

```text
system: You are a model router for a coding agent... Respond with JSON only.
user:   benchmark descriptions and scores
        available configs in candidate preference order
        original agent system prompt and tool names
        visible conversation prefix, without private thinking blocks
        "Which is the weakest model that will still succeed from here?"
assistant: {"provider":"fireworks","model":"deepseek-v4-flash","thinkingLevel":"high"}
```

The actual strings are stored in the row’s `messages` array; `meta` records its
decision ID, task, one-indexed turn, offered configs, label, variant, and sampled
metric keys.

A **hard row** is one whose label is not the first offered config. Since the
trivial always-first policy can dominate overall accuracy, hard-row accuracy is
the important diagnostic. With `--hard-oversample <n>`, the exporter finds the
largest hard-label class and targets `n` times that count for every hard label.
It repeatedly re-renders eligible decisions with fresh subset, metric, and
score-jitter samples until targets are met or no more rows can be produced.
Any shortfall is recorded in `stats.json`; validation is never oversampled.

Useful export controls include:

- `--subsets-per-fork <n>`: offered-model variants per decision, default `3`;
- `--metrics-per-row-min <n>` and `--metrics-per-row-max <n>`: how many eval
  metrics each prompt receives, defaults `2` and `4`;
- `--val-fraction <fraction>`: task-level validation share, default `0.1`;
- `--max-prompt-chars <n>`: whole-prompt budget, default `88000`; old transcript
  messages are removed as whole units when needed; and
- `--seed <n>`: deterministic split and sampling seed.

The default prompt budget targets roughly a 32K-token training window for
code-heavy traces, while the reference trainer defaults to 16K tokens. Set
`--max-seq-length 32768` on the trainer or lower `--max-prompt-chars` during
export so the two limits match your experiment.

## Train the reference SFT router

Training is intended for a CUDA GPU machine. Install the Python dependencies:

```bash
pip install "transformers>=4.51" "trl>=0.17" peft bitsandbytes datasets accelerate
```

QLoRA keeps the base model quantized and trains small low-rank adaptation (LoRA)
weights instead of updating every model parameter. The default rank of `32` is
the adapter’s low-rank width.

Run QLoRA SFT:

```bash
python training/train_router_sft.py \
  --train runs/swebench-first100/router-sft/train.jsonl \
  --val runs/swebench-first100/router-sft/val.jsonl \
  --out runs/swebench-first100/router-sft/adapter
```

The default base model is `Qwen/Qwen3.6-35B-A3B`. Override it with `--model`.
The trainer masks the prompt and trains only on the assistant’s model-selection
JSON. It defaults to a 16,384-token window, two epochs, batch size one with 16
accumulation steps, and a rank-32 LoRA.

Evaluate the raw base model first to establish a baseline:

```bash
python training/eval_router_sft.py \
  --data runs/swebench-first100/router-sft/val.jsonl \
  --out runs/swebench-first100/router-sft/base-predictions.jsonl
```

Then evaluate the adapter:

```bash
python training/eval_router_sft.py \
  --data runs/swebench-first100/router-sft/val.jsonl \
  --adapter runs/swebench-first100/router-sft/adapter \
  --out runs/swebench-first100/router-sft/adapter-predictions.jsonl
```

The evaluator reports valid-JSON rate, offered-model rate, overall exact match,
and hard-row exact match. Overall exact match can look strong under an
always-first policy, so compare the hard slice before judging the router.

## Advanced: repeated verification and policy/DPO data

DPO stands for Direct Preference Optimization. This project borrows its
chosen-versus-rejected margin objective for a fixed model-selection action
space; the exact adaptation is described below.

The policy path is for experiments that need reliability estimates rather than
a single pass/fail observation. A hard decision is a usable source decision
whose preferred model is not the first config in candidate order. Verification
reruns each non-baseline candidate suffix at those decisions with fresh model
calls, merges only models that pass every complete verification sample into a
copied run, then exports observed pass rates and weighted model preferences. A
missing or incomplete verification decision aborts the merge rather than being
counted as a failure.

### 1. Plan and execute repeated verification

First write a plan without launching work:

```bash
bun run verify:router-decisions -- \
  --source-run-dir runs/swebench-first100 \
  --models fireworks/deepseek-v4-flash:high,fireworks/glm-5p2:high,fireworks/deepseek-v4-pro:high \
  --sample-count 2 \
  --max-verification-forks 900
```

Review `router-verification/verification-plan.json`, especially the fork count
and output directories. Re-run with the same arguments plus `--execute` to
clone the source run, launch the verification samples, and merge strict labels
into a separate verified run. The command refuses to mutate the source run.

Disk and cost guards default to at least 120 GiB free and at most 900 planned
verification forks. Override them deliberately with `--min-free-gib` and
`--max-verification-forks`.

### 2. Export policy rows

Use the verified run for labels and the original run for source outcomes:

```bash
bun run dataset:router-policy -- \
  --run-dir runs/swebench-first100-verified-labels-r2 \
  --source-run-dir runs/swebench-first100 \
  --models fireworks/deepseek-v4-flash:high,fireworks/glm-5p2:high,fireworks/deepseek-v4-pro:high \
  --evals evals/evals.aa.json \
  --out-dir runs/swebench-first100/router-policy
```

The exporter writes `train.jsonl`, `val.jsonl`, and `stats.json`. Every row
contains the full visible trace and candidate outcomes with attempts, passes,
pass rate, and cost rung. Training rows include optional offered-model subsets;
validation rows use the full available action set.

### 3. Build weighted preference rows

Choose training decision IDs as JSONL, one object per line:

```json
{"decisionId":"pallets__flask-5014--turn-003"}
```

Selection is intentionally external: `dataset:router-dpo` does not decide which
experiment’s decisions belong in training. A simple default is to select every
full-action row from `router-policy/train.jsonl`, preserving the policy
exporter’s task-disjoint validation split:

```bash
python3 - <<'PY'
import json

seen = set()
with open("runs/swebench-first100/router-policy/train.jsonl") as source, \
     open("train-decision-ids.jsonl", "w") as output:
    for line in source:
        row = json.loads(line)
        decision_id = row["meta"]["decisionId"]
        if row["meta"]["variant"] == "full" and decision_id not in seen:
            output.write(json.dumps({"decisionId": decision_id}) + "\n")
            seen.add(decision_id)
PY
```

If you use a narrower selection, define it before looking at held-out results,
restrict it to training tasks, and record the rule to avoid selection bias.
Build DPO rows with:

```bash
bun run dataset:router-dpo -- \
  --policy-data runs/swebench-first100/router-policy/train.jsonl \
  --policy-data runs/swebench-first100/router-policy/val.jsonl \
  --train-decision-ids train-decision-ids.jsonl \
  --out-dir runs/swebench-first100/router-dpo
```

The exporter uses full-action-set rows for selected decisions, creates weighted
pairwise preferences from observed reliability and cost, and writes a
task-disjoint eval split. Decisions from a selected training task are excluded
from evaluation even when their IDs were not selected.

### 4. Train and evaluate the action head

Here “DPO” is a decision-balanced pairwise preference objective, not
full-language-model DPO. The trainer freezes the base model and an existing SFT
adapter, takes the final hidden state of each full-trace prompt, and trains a
linear **action head** with one logit per model config. Weighted chosen/rejected
pairs push its log-probability margins away from the head’s initial reference
logits. Pair weights are normalized within each decision so decisions with more
candidate pairs do not dominate training.

Train the action head with:

```bash
python training/train_router_dpo.py \
  --train runs/swebench-first100/router-dpo/train.jsonl \
  --eval runs/swebench-first100/router-dpo/eval.jsonl \
  --init-adapter runs/swebench-first100/router-sft/adapter \
  --out runs/swebench-first100/router-dpo/head
```

Evaluate a saved checkpoint against stored official outcomes:

```bash
python training/eval_router_dpo.py \
  --data runs/swebench-first100/router-dpo/eval.jsonl \
  --checkpoint runs/swebench-first100/router-dpo/head \
  --feature-cache runs/swebench-first100/router-dpo/eval-features.pt \
  --out-json runs/swebench-first100/router-dpo/eval-metrics.json \
  --out-rows runs/swebench-first100/router-dpo/eval-predictions.jsonl
```

Feature encoding requires CUDA and rejects rows beyond the configured token
limit instead of truncating them silently.

These scripts end at offline checkpoints, predictions, and metrics. The SFT
output is a LoRA adapter; the policy output is a `policy_head.pt` plus
`policy_config.json` describing its fixed action vocabulary and base
model/adapter. Actions are serialized in cost-rung order, with model ID as the
tie-breaker, and evaluation rejects data whose action list differs from the
checkpoint. This repository does not provide a serving command or coding-agent
integration for either artifact.

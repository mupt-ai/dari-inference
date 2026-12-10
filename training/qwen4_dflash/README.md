# Training a Qwen4 draft model

Fine-tunes RadixArk's DFlash 2 draft model (`RadixArk/Qwen4-35B-A3B-Dflash2`,
Apache-2.0) on what Qwen4-35B-A3B itself writes in the prompts this engine
serves, weighted toward coding-agent turns and tool calls. Runs on one 80 GB
GPU.

1. `generate.py`: on-policy text from a vLLM server over the target: agent
   loops over real repositories (tool calls executed, shell commands in a
   container without network), code, edits, chat and single tool calls.
2. `capture.py`: the target's tapped features for every position, run once
   with transformers in bf16.
3. `train.py`: SpecForge's DFlash 2 objective; the projection of the taps and
   its norm stay frozen. Prints held-out tokens a round per kind of text.
4. `delta.py`: the trained model as a compressed difference from the
   published one.

Held-out tokens a round, seven drafts verified (RadixArk's drafter; after
3,000 steps on 7,224 sequences, about 50 minutes on an H100; then the
published model, `dari-ai/Qwen4-35B-A3B-DFlash2-Agent`, after 6,000 steps on
19,724 sequences with the target's top 32 logits, about 3 hours):

| | agent | calls | chat | code | edit |
| --- | ---: | ---: | ---: | ---: | ---: |
| RadixArk | 3.41 | 3.20 | 2.73 | 4.39 | 5.79 |
| 3,000 steps | 5.53 | 5.05 | 2.77 | 4.42 | 5.85 |
| published | 5.58 | 5.25 | 2.79 | 4.44 | 5.91 |

Its features were captured with `--topk 32` (`--topk-only` adds the logits to
an earlier capture; `--feat-fp8` halves the disk at no loss), then trained with:

```bash
python -m training.qwen4_dflash.train DRAFT TARGET FEATURES OUT --held EVAL \
    --steps 6000 --warm 300 --rate 1.4e-4 --min-rate 0.02 --windows 16 \
    --anchors 256 --gamma 5.0 --sel-weight 1.0 --kl 0.9 --kl-sel 0.8 \
    --kl-temp 0.9 --sp 0.05 --ema 0.995 \
    --mix agent=4.0,calls=1.2,code=3.0,edit=1.2,chat=3.6 --bf16 --compile
```

Each script's docstring gives its usage; run them as
`python -m training.qwen4_dflash.<name>` from the `dari-inference` root.

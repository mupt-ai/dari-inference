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

Held-out tokens a round, seven drafts verified (RadixArk's drafter, then after
3,000 steps on 7,224 sequences, about 50 minutes on an H100):

| | agent | calls | chat | code | edit |
| --- | ---: | ---: | ---: | ---: | ---: |
| published | 3.41 | 3.20 | 2.73 | 4.39 | 5.79 |
| fine-tuned | 5.53 | 5.05 | 2.77 | 4.42 | 5.85 |

Each script's docstring gives its usage; run them as
`python -m training.qwen4_dflash.<name>` from the `dari-inference` root.

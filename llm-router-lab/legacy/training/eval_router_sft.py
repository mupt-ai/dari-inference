"""Greedy-decode router predictions over a router-sft JSONL split and score
them against the labels. Works for the raw base model (baseline) or with
--adapter for a trained LoRA.

Run:
    python training/eval_router_sft.py \
        --data runs/<run>/router-sft/val.jsonl \
        --out baseline_val.jsonl [--adapter runs/<run>/router-sft/adapter]
"""

import argparse
import json
import re

import torch
from transformers import AutoModelForCausalLM, AutoTokenizer, BitsAndBytesConfig


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data", required=True, help="val.jsonl or train.jsonl from dataset:router-sft")
    parser.add_argument("--out", required=True, help="per-row predictions JSONL")
    parser.add_argument("--model", default="Qwen/Qwen3.6-35B-A3B")
    parser.add_argument("--adapter", default=None, help="optional LoRA adapter dir")
    parser.add_argument("--max-new-tokens", type=int, default=64)
    parser.add_argument("--limit", type=int, default=None, help="evaluate only the first N rows")
    return parser.parse_args()


def extract_prediction(text: str) -> dict | None:
    # Strip any thinking block, then take the first JSON object.
    text = re.sub(r"<think>.*?(</think>|$)", "", text, flags=re.S)
    match = re.search(r"\{[^{}]*\}", text)
    if not match:
        return None
    try:
        parsed = json.loads(match.group(0))
    except json.JSONDecodeError:
        return None
    if not isinstance(parsed, dict):
        return None
    return parsed


def prediction_id(pred: dict | None) -> str | None:
    if pred is None:
        return None
    provider, model, thinking = pred.get("provider"), pred.get("model"), pred.get("thinkingLevel")
    if not all(isinstance(v, str) for v in (provider, model, thinking)):
        return None
    return f"{provider}/{model}:{thinking}"


def main() -> None:
    args = parse_args()
    rows = [json.loads(line) for line in open(args.data)]
    if args.limit is not None:
        rows = rows[: args.limit]

    tokenizer = AutoTokenizer.from_pretrained(args.model)
    model = AutoModelForCausalLM.from_pretrained(
        args.model,
        dtype=torch.bfloat16,
        device_map="auto",
        quantization_config=BitsAndBytesConfig(
            load_in_4bit=True,
            bnb_4bit_quant_type="nf4",
            bnb_4bit_compute_dtype=torch.bfloat16,
            bnb_4bit_use_double_quant=True,
        ),
    )
    if args.adapter:
        from peft import PeftModel

        model = PeftModel.from_pretrained(model, args.adapter)
    model.eval()

    counts = {"n": 0, "json_valid": 0, "offered": 0, "exact": 0, "hard_n": 0, "hard_exact": 0, "forced_n": 0, "forced_exact": 0}
    with open(args.out, "w") as out:
        for index, row in enumerate(rows):
            prompt_messages = row["messages"][:2]
            try:
                prompt = tokenizer.apply_chat_template(
                    prompt_messages, tokenize=False, add_generation_prompt=True, enable_thinking=False
                )
            except TypeError:
                prompt = tokenizer.apply_chat_template(prompt_messages, tokenize=False, add_generation_prompt=True)
            inputs = tokenizer(prompt, return_tensors="pt").to(model.device)
            with torch.no_grad():
                output = model.generate(
                    **inputs, max_new_tokens=args.max_new_tokens, do_sample=False, pad_token_id=tokenizer.eos_token_id
                )
            completion = tokenizer.decode(output[0][inputs["input_ids"].shape[1] :], skip_special_tokens=True)

            meta = row["meta"]
            predicted = prediction_id(extract_prediction(completion))
            label = meta["label"]
            is_forced = meta.get("forcedMax") is True
            is_hard = label != meta["offeredModels"][0] and not is_forced
            counts["n"] += 1
            counts["json_valid"] += predicted is not None
            counts["offered"] += predicted in meta["offeredModels"]
            counts["exact"] += predicted == label
            counts["hard_n"] += is_hard
            counts["hard_exact"] += is_hard and predicted == label
            counts["forced_n"] += is_forced
            counts["forced_exact"] += is_forced and predicted == label
            out.write(
                json.dumps(
                    {
                        "decisionId": meta["decisionId"],
                        "label": label,
                        "predicted": predicted,
                        "hard": is_hard,
                        "forcedMax": is_forced,
                        "raw": completion[:200],
                    }
                )
                + "\n"
            )
            if (index + 1) % 10 == 0:
                print(f"{index + 1}/{len(rows)} exact={counts['exact'] / counts['n']:.3f}", flush=True)

    n = counts["n"]
    print(f"n={n}")
    print(f"json_valid={counts['json_valid'] / n:.3f}")
    print(f"offered={counts['offered'] / n:.3f}")
    print(f"exact={counts['exact'] / n:.3f}")
    if counts["hard_n"] > 0:
        print(f"hard rows (label != weakest offered): {counts['hard_n']}, exact={counts['hard_exact'] / counts['hard_n']:.3f}")
    if counts["forced_n"] > 0:
        print(f"forced-max rows (no config passed): {counts['forced_n']}, exact={counts['forced_exact'] / counts['forced_n']:.3f}")
    print(f"wrote {args.out}")


if __name__ == "__main__":
    main()

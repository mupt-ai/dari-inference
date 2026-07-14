"""QLoRA SFT for the model router on a single H100.

Consumes train/val JSONL from `bun run dataset:router-sft` (each row has a
`messages` list; other columns are ignored).

Setup:
    pip install "transformers>=4.51" "trl>=0.17" peft bitsandbytes datasets accelerate

Run:
    python training/train_router_sft.py \
        --train runs/<run>/router-sft/train.jsonl \
        --val runs/<run>/router-sft/val.jsonl \
        --out runs/<run>/router-sft/adapter
"""

import argparse

import torch
from datasets import load_dataset
from peft import LoraConfig
from transformers import AutoModelForCausalLM, AutoTokenizer, BitsAndBytesConfig
from trl import SFTConfig, SFTTrainer


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--train", required=True, help="train.jsonl from dataset:router-sft")
    parser.add_argument("--val", required=True, help="val.jsonl from dataset:router-sft")
    parser.add_argument("--out", required=True, help="output dir for the LoRA adapter")
    parser.add_argument("--model", default="Qwen/Qwen3.6-35B-A3B")
    parser.add_argument("--max-seq-length", type=int, default=16384)
    parser.add_argument("--epochs", type=float, default=2.0)
    parser.add_argument("--lr", type=float, default=1e-4)
    parser.add_argument("--batch-size", type=int, default=1)
    parser.add_argument("--grad-accum", type=int, default=16)
    parser.add_argument("--lora-r", type=int, default=32)
    parser.add_argument("--lora-alpha", type=int, default=64)
    parser.add_argument("--seed", type=int, default=7)
    return parser.parse_args()


def main() -> None:
    args = parse_args()

    dataset = load_dataset("json", data_files={"train": args.train, "val": args.val})
    keep = ["messages"]
    dataset = dataset.remove_columns([c for c in dataset["train"].column_names if c not in keep])

    tokenizer = AutoTokenizer.from_pretrained(args.model)

    model = AutoModelForCausalLM.from_pretrained(
        args.model,
        torch_dtype=torch.bfloat16,
        device_map="auto",
        quantization_config=BitsAndBytesConfig(
            load_in_4bit=True,
            bnb_4bit_quant_type="nf4",
            bnb_4bit_compute_dtype=torch.bfloat16,
            bnb_4bit_use_double_quant=True,
        ),
    )

    peft_config = LoraConfig(
        r=args.lora_r,
        lora_alpha=args.lora_alpha,
        lora_dropout=0.05,
        bias="none",
        task_type="CAUSAL_LM",
        target_modules="all-linear",
    )

    sft_config = SFTConfig(
        output_dir=args.out,
        num_train_epochs=args.epochs,
        per_device_train_batch_size=args.batch_size,
        per_device_eval_batch_size=args.batch_size,
        gradient_accumulation_steps=args.grad_accum,
        learning_rate=args.lr,
        lr_scheduler_type="cosine",
        warmup_ratio=0.03,
        bf16=True,
        max_length=args.max_seq_length,
        packing=False,
        # Train only on the assistant JSON completion; the prompt (evals,
        # model list, transcript) is masked out. Requires a chat template
        # with {% generation %} markers, which Qwen3-family templates have.
        assistant_only_loss=True,
        gradient_checkpointing=True,
        gradient_checkpointing_kwargs={"use_reentrant": False},
        optim="paged_adamw_8bit",
        # Disable the MoE load-balancing aux loss (trl re-enables it on the
        # model config whenever this is nonzero): accumulating router logits
        # for 16k-token sequences OOMs an 80GB GPU, and expert balance
        # barely moves during a short LoRA SFT.
        router_aux_loss_coef=0.0,
        logging_steps=5,
        eval_strategy="steps",
        eval_steps=25,
        save_strategy="epoch",
        seed=args.seed,
        # Events land in <out>/runs/ (transformers 5.x ignores logging_dir).
        report_to="tensorboard",
    )

    trainer = SFTTrainer(
        model=model,
        args=sft_config,
        train_dataset=dataset["train"],
        eval_dataset=dataset["val"],
        processing_class=tokenizer,
        peft_config=peft_config,
    )
    trainer.train()
    trainer.save_model(args.out)
    print(f"adapter saved to {args.out}")


if __name__ == "__main__":
    main()

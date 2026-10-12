import json
import tempfile
import unittest
from pathlib import Path

import numpy as np
from safetensors.numpy import load_file, save_file

from export_tinker_adapter import to_peft_adapter

RANK = 2
PREFIX = "base_model.model.model.layers.0.linear_attn"


def tinker_adapter(directory: Path) -> dict[str, np.ndarray]:
    rng = np.random.default_rng(0)
    tensors = {}
    for part, rows in (("q", 3), ("k", 3), ("v", 5)):
        tensors[f"{PREFIX}.in_proj_{part}.lora_A.weight"] = rng.normal(size=(RANK, 4)).astype(np.float32)
        tensors[f"{PREFIX}.in_proj_{part}.lora_B.weight"] = rng.normal(size=(rows, RANK)).astype(np.float32)
    for ab, shape in (("A", (RANK, 4)), ("B", (4, RANK))):
        tensors[f"{PREFIX}.out_proj.lora_{ab}.weight"] = rng.normal(size=shape).astype(np.float32)
    tensors["base_model.model.model.unembed_tokens.lora_A.weight"] = rng.normal(size=(RANK, 4)).astype(np.float32)
    tensors["base_model.model.model.unembed_tokens.lora_B.weight"] = rng.normal(size=(7, RANK)).astype(np.float32)
    save_file(tensors, str(directory / "adapter_model.safetensors"))
    (directory / "adapter_config.json").write_text(json.dumps({
        "r": RANK, "lora_alpha": RANK, "inference_mode": False,
        "base_model_name_or_path": None, "target_modules": "all-linear",
    }))
    return tensors


class ToPeftAdapterTest(unittest.TestCase):
    def test_fuses_linear_attention_qkv_and_renames_the_unembedding(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            raw, out = Path(tmp) / "raw", Path(tmp) / "out"
            raw.mkdir()
            source = tinker_adapter(raw)
            to_peft_adapter(raw, out, "Qwen/Qwen3.8-27B")
            converted = load_file(str(out / "adapter_model.safetensors"))
            config = json.loads((out / "adapter_config.json").read_text())

        a = converted[f"{PREFIX}.in_proj_qkv.lora_A.weight"]
        b = converted[f"{PREFIX}.in_proj_qkv.lora_B.weight"]
        expected = np.concatenate([
            source[f"{PREFIX}.in_proj_{part}.lora_B.weight"] @ source[f"{PREFIX}.in_proj_{part}.lora_A.weight"]
            for part in ("q", "k", "v")
        ])
        np.testing.assert_allclose(b @ a, expected, rtol=1e-6)
        self.assertEqual(a.shape, (RANK * 3, 4))
        self.assertIn("base_model.model.lm_head.lora_B.weight", converted)
        self.assertFalse(any("in_proj_q." in key or "unembed_tokens" in key for key in converted))
        self.assertEqual(config["target_modules"], ["in_proj_qkv", "lm_head", "out_proj"])
        self.assertEqual(config["rank_pattern"], {"in_proj_qkv": RANK * 3})
        self.assertEqual(config["alpha_pattern"], {"in_proj_qkv": RANK * 3})
        self.assertTrue(config["inference_mode"])
        self.assertEqual(config["base_model_name_or_path"], "Qwen/Qwen3.8-27B")


if __name__ == "__main__":
    unittest.main()

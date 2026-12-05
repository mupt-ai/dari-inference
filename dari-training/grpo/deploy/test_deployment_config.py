from dataclasses import asdict
import hashlib
import json
from pathlib import Path
import sys
import tempfile
import unittest

from deployment_config import (
    UPLOAD_FILES,
    load_deployment_config,
    validate_checkpoint,
)


class DeploymentConfigTest(unittest.TestCase):
    def test_public_policy_config_matches_the_prod_deploy_config(self) -> None:
        # dari/policy-server/dari-router-1.1.json is the self-hosted copy of
        # the prod config's artifact, service, and runtime; it must not drift.
        deploy_dir = Path(__file__).resolve().parent
        public_dir = deploy_dir.parents[2] / "dari" / "policy-server"
        sys.path.insert(0, str(public_dir))
        try:
            from config import load_config
        finally:
            sys.path.remove(str(public_dir))
        public = load_config(public_dir / "dari-router-1.1.json")
        private = asdict(load_deployment_config(deploy_dir / "dari-router-1-1-prod.json"))
        for section in ("artifact", "service", "runtime"):
            for key, value in public[section].items():
                expected = private[section][key]
                self.assertEqual(
                    value,
                    list(expected) if isinstance(expected, tuple) else expected,
                    f"{section}.{key}",
                )
        self.assertEqual(public["hugging_face"]["repo_id"], private["hugging_face"]["repo_id"])

    def test_loads_reviewed_release_configs(self) -> None:
        deploy_dir = Path(__file__).resolve().parent
        configs = {
            name: load_deployment_config(deploy_dir / f"{name}.json")
            for name in (
                "dari-router-1-0-dev",
                "dari-router-1-0-prod",
            )
        }

        prod = configs["dari-router-1-0-prod"]
        self.assertEqual(prod.hugging_face.repo_id, "dari-ai/dari-router-1.0")
        self.assertEqual(prod.service.served_model, "dari-router-1.0")
        self.assertEqual(prod.modal.app_name, "dari-router-1-0-prod")
        self.assertEqual(prod.modal.environment, "dari-prod")
        self.assertEqual(prod.modal.gpu_min_containers, 1)
        self.assertEqual(prod.modal.gpu_max_containers, 2)
        self.assertFalse(prod.hugging_face.allow_overwrite)
        # Serving must render the same low-effort prompt the evals measured.
        self.assertEqual(prod.service.reasoning_strength, "low")
        dev = configs["dari-router-1-0-dev"]
        self.assertEqual(dev.service.reasoning_strength, "low")
        self.assertEqual(dev.modal.environment, "dari-dev")
        self.assertEqual(dev.modal.model_cache_environment, "dari-prod")
        self.assertEqual(dev.modal.gpu_min_containers, 0)
        self.assertEqual(dev.modal.gateway_min_containers, 0)
        self.assertEqual(
            dev.artifact.expected_merged_sha256,
            prod.artifact.expected_merged_sha256,
        )
        self.assertEqual(dev.service.image_input, prod.service.image_input)

    def test_image_input_defaults_to_text_only(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            config_path, _ = write_fixture(root)

            config = load_deployment_config(config_path)

        self.assertIsNone(config.service.image_input)
        self.assertIsNone(config.runtime_payload(root, "rev")["service"]["image_input"])

    def test_parses_image_input_limits(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            config_path, raw = write_fixture(root)
            raw["service"]["imageInput"] = {"maxImages": 8, "maxImageEdge": 1024}
            config_path.write_text(json.dumps(raw))

            config = load_deployment_config(config_path)
            payload = config.runtime_payload(root, "rev")

        self.assertEqual(config.service.image_input.max_images, 8)
        self.assertEqual(config.service.image_input.max_image_edge, 1024)
        self.assertEqual(
            payload["service"]["image_input"], {"max_images": 8, "max_image_edge": 1024}
        )

    def test_parses_the_trained_lease_menu(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            config_path, raw = write_fixture(root)
            self.assertIsNone(load_deployment_config(config_path).service.lease_turns)

            raw["service"]["leaseProtocol"] = True
            raw["service"]["leaseTurns"] = {"min": 5, "max": 8}
            config_path.write_text(json.dumps(raw))
            config = load_deployment_config(config_path)
            self.assertEqual(config.service.lease_turns, (5, 6, 7, 8))
            self.assertEqual(config.runtime_payload(root, "rev")["service"]["lease_turns"], (5, 6, 7, 8))

            raw["service"]["leaseProtocol"] = False
            config_path.write_text(json.dumps(raw))
            with self.assertRaisesRegex(ValueError, "requires service.leaseProtocol"):
                load_deployment_config(config_path)

    def test_rejects_malformed_image_input(self) -> None:
        for image_input in (
            {"maxImages": 8},
            {"maxImages": 0, "maxImageEdge": 1024},
            {"maxImages": 8, "maxImageEdge": 32},
            {"maxImages": 8, "maxImageEdge": 1024, "extra": True},
            "yes",
        ):
            with self.subTest(image_input=image_input), tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                config_path, raw = write_fixture(root)
                raw["service"]["imageInput"] = image_input
                config_path.write_text(json.dumps(raw))

                with self.assertRaises(ValueError):
                    load_deployment_config(config_path)

    def test_reasoning_strength_defaults_to_template_effort(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            config_path, _ = write_fixture(root)

            config = load_deployment_config(config_path)

        self.assertIsNone(config.service.reasoning_strength)

    def test_accepts_known_reasoning_strengths(self) -> None:
        for strength in ("low", "medium", "xhigh"):
            with tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                config_path, raw = write_fixture(root)
                raw["service"]["reasoningStrength"] = strength
                config_path.write_text(json.dumps(raw))

                config = load_deployment_config(config_path)

            self.assertEqual(config.service.reasoning_strength, strength)

    def test_rejects_unknown_reasoning_strength(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            config_path, raw = write_fixture(root)
            raw["service"]["reasoningStrength"] = "high"
            config_path.write_text(json.dumps(raw))

            with self.assertRaises(ValueError):
                load_deployment_config(config_path)

    def test_loads_config_and_builds_runtime_payload(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            config_path, _ = write_fixture(root)
            config = load_deployment_config(config_path)
            payload = config.runtime_payload(root / "resolved", "abc123")

        self.assertEqual(config.hugging_face.repo_id, "private-org/router-grpo-v10")
        self.assertEqual(config.modal.gpu_min_containers, 0)
        self.assertEqual(config.modal.gpu_max_containers, 1)
        self.assertEqual(payload["resolved"]["hf_revision"], "abc123")
        self.assertEqual(payload["artifact"]["base_model"], "Qwen/Qwen3.6-35B-A3B")

    def test_accepts_the_router_candidate_pair_ceiling(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            config_path, raw = write_fixture(root)
            raw["service"]["maxActions"] = 700
            config_path.write_text(json.dumps(raw))

            config = load_deployment_config(config_path)

        self.assertEqual(config.service.max_actions, 700)

    def test_rejects_actions_above_the_router_candidate_pair_ceiling(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            config_path, raw = write_fixture(root)
            raw["service"]["maxActions"] = 701
            config_path.write_text(json.dumps(raw))

            with self.assertRaisesRegex(ValueError, "from 2 to 700"):
                load_deployment_config(config_path)

    def test_accepts_a_disabled_thinking_budget(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            config_path, raw = write_fixture(root)
            raw["service"]["maxThinkingTokens"] = 0
            config_path.write_text(json.dumps(raw))

            config = load_deployment_config(config_path)

        self.assertEqual(config.service.max_thinking_tokens, 0)

    def test_rejects_unknown_config_keys(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            config_path, raw = write_fixture(root)
            raw["modal"]["typo"] = True
            config_path.write_text(json.dumps(raw))
            with self.assertRaisesRegex(ValueError, "unknown=\\['typo'\\]"):
                load_deployment_config(config_path)

    def test_validates_exact_checkpoint_identity(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            config_path, _ = write_fixture(root)
            config = load_deployment_config(config_path)
            identity = validate_checkpoint(root / "checkpoint", config)

        self.assertEqual(
            identity.adapter_sha256,
            hashlib.sha256(b"frozen-adapter").hexdigest(),
        )
        self.assertEqual(identity.target_modules, ("q_proj", "v_proj"))
        self.assertEqual(
            UPLOAD_FILES,
            ("adapter_config.json", "adapter_model.safetensors"),
        )

    def test_rejects_adapter_hash_mismatch(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            config_path, raw = write_fixture(root)
            raw["artifact"]["expectedAdapterSha256"] = "0" * 64
            config_path.write_text(json.dumps(raw))
            config = load_deployment_config(config_path)
            with self.assertRaisesRegex(ValueError, "adapter SHA-256 mismatch"):
                validate_checkpoint(root / "checkpoint", config)

    def test_rejects_public_privacy_switch_and_unsafe_disk_default(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            config_path, raw = write_fixture(root)
            raw["huggingFace"]["private"] = False
            config_path.write_text(json.dumps(raw))
            with self.assertRaisesRegex(ValueError, "unknown=\\['private'\\]"):
                load_deployment_config(config_path)

            raw["huggingFace"].pop("private")
            raw["modal"]["gpuEphemeralDiskMiB"] = 65536
            config_path.write_text(json.dumps(raw))
            with self.assertRaisesRegex(ValueError, "at least 524288"):
                load_deployment_config(config_path)

    def test_gateway_timeout_covers_gpu_cold_start_and_inference(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            config_path, raw = write_fixture(root)
            raw["modal"]["gatewayTimeoutSeconds"] = 779
            config_path.write_text(json.dumps(raw))
            with self.assertRaisesRegex(ValueError, "must cover"):
                load_deployment_config(config_path)


def write_fixture(root: Path) -> tuple[Path, dict]:
    checkpoint = root / "checkpoint"
    checkpoint.mkdir()
    adapter_bytes = b"frozen-adapter"
    (checkpoint / "adapter_model.safetensors").write_bytes(adapter_bytes)
    (checkpoint / "adapter_config.json").write_text(
        json.dumps(
            {
                "base_model_name_or_path": "Qwen/Qwen3.6-35B-A3B",
                "r": 32,
                "lora_alpha": 64,
                "inference_mode": True,
                "target_modules": ["q_proj", "v_proj"],
            }
        )
    )
    config = {
        "schemaVersion": 1,
        "artifact": {
            "expectedAdapterSha256": hashlib.sha256(adapter_bytes).hexdigest(),
            "baseModel": "Qwen/Qwen3.6-35B-A3B",
            "baseRevision": "995ad96eacd98c81ed38be0c5b274b04031597b0",
            "loraRank": 32,
            "loraAlpha": 64,
            "mergedModelName": "router-grpo-v10-merged",
            "expectedMergedSha256": "a" * 64,
        },
        "huggingFace": {
            "repoId": "private-org/router-grpo-v10",
            "allowOverwrite": False,
            "commitMessage": "Upload frozen adapter",
        },
        "service": {
            "servedModel": "router-grpo-v10-nf4",
            "maxPromptTokens": 65536,
            "maxActions": 26,
            "maxThinkingTokens": 256,
        },
        "modal": {
            "appName": "router-grpo-v10-nf4",
            "environment": "main",
            "apiSecretName": "router-grpo-v10-nf4",
            "modelCacheVolume": "router-grpo-huggingface-cache",
            "gpu": "H100",
            "gpuMinContainers": 0,
            "gpuMaxContainers": 1,
            "gpuScaledownWindowSeconds": 60,
            "gpuStartupTimeoutSeconds": 420,
            "gpuTimeoutSeconds": 180,
            "gpuEphemeralDiskMiB": 524288,
            "gatewayMinContainers": 0,
            "gatewayMaxContainers": 2,
            "gatewayScaledownWindowSeconds": 30,
            "gatewayTimeoutSeconds": 840,
        },
        "runtime": {
            "python": "3.10",
            "cudaImage": "nvidia/cuda:13.0.2-cudnn-devel-ubuntu22.04",
            "transformers": "5.13.0",
            "fastapi": ">=0.116,<1",
            "vllm": "0.26.0",
        },
    }
    config_path = root / "deployment.json"
    config_path.write_text(json.dumps(config))
    return config_path, config

class VllmEngineConfigTest(unittest.TestCase):
    def test_parses_the_vllm_runtime_and_merged_artifact(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            config_path, _ = write_fixture(root)
            config = load_deployment_config(config_path)

        self.assertEqual(config.runtime.vllm, "0.26.0")
        self.assertEqual(config.artifact.merged_model_name, "router-grpo-v10-merged")
        self.assertEqual(config.artifact.expected_merged_sha256, "a" * 64)

    def test_requires_the_vllm_pin(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            config_path, raw = write_fixture(root)
            del raw["runtime"]["vllm"]
            config_path.write_text(json.dumps(raw))
            with self.assertRaisesRegex(ValueError, "missing=\\['vllm'\\]"):
                load_deployment_config(config_path)

    def test_requires_the_merged_artifact(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            config_path, raw = write_fixture(root)
            del raw["artifact"]["mergedModelName"]
            config_path.write_text(json.dumps(raw))
            with self.assertRaisesRegex(ValueError, "missing=\\['mergedModelName'\\]"):
                load_deployment_config(config_path)

    def test_accepts_a_gpu_fallback_list(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            config_path, raw = write_fixture(root)
            raw["modal"]["gpu"] = "A100-80GB, H100"
            config_path.write_text(json.dumps(raw))

            config = load_deployment_config(config_path)

        self.assertEqual(config.modal.gpu, "A100-80GB,H100")

    def test_rejects_empty_gpu_fallback_entries(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            config_path, raw = write_fixture(root)
            raw["modal"]["gpu"] = "A100-80GB,,H100"
            config_path.write_text(json.dumps(raw))
            with self.assertRaisesRegex(ValueError, "comma-separated GPU types"):
                load_deployment_config(config_path)

    def test_rejects_the_removed_engine_selector(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            config_path, raw = write_fixture(root)
            raw["runtime"]["engine"] = "transformers-nf4"
            config_path.write_text(json.dumps(raw))
            with self.assertRaisesRegex(ValueError, "unknown=\\['engine'\\]"):
                load_deployment_config(config_path)


if __name__ == "__main__":
    unittest.main()

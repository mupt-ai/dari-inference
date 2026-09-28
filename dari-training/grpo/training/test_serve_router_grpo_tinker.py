import itertools
import json
import math
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest

from tinker import types
import torch

from policy_requests import parse_sample_request, parse_update_request
from router_grpo import (
    CompletionLogprobRequest,
    _completion_token_logprob,
    clipped_grpo_loss,
    constrained_choices,
)
from serve_router_grpo_tinker import STATE_FILE, TinkerPolicyConfig, TinkerPolicyRuntime

VOCAB = 128
THINK_END = 1
EOS = 2


class Tokenizer:
    """Character-level tokenizer: every digit is its own token, so lease
    menus branch per digit the way Qwen's tokenizer does."""

    eos_token_id = EOS
    unk_token_id = 0

    def encode(self, text, add_special_tokens=False):
        return [ord(character) for character in text]

    def decode(self, ids, skip_special_tokens=True):
        return "".join(chr(token) for token in ids if token >= 32)

    def convert_tokens_to_ids(self, token):
        return THINK_END if token == "</think>" else 0

    def apply_chat_template(self, messages, tokenize, add_generation_prompt, **kwargs):
        return self.encode("".join(message["content"] for message in messages) + ">")


def logits(context):
    """A deterministic stand-in for the model's next-token logits."""
    seed = sum((index + 1) * token for index, token in enumerate(context[-4:])) + len(context)
    return torch.randn(VOCAB, generator=torch.Generator().manual_seed(seed), dtype=torch.float64)


def next_logprobs(context):
    return torch.log_softmax(logits(context), dim=-1)


class Sampler:
    def __init__(self, thinking_tokens):
        self.thinking_tokens = thinking_tokens
        self.scoring_calls = 0

    def sample(self, prompt, num_samples, sampling_params, include_prompt_logprobs=False,
               target_prompt_logprobs=None):
        tokens = prompt.to_ints()
        if target_prompt_logprobs is None:
            generated = self.thinking_tokens[: sampling_params.max_tokens]
            # Like Tinker, a matched stop token ends sampling, is reported as
            # stop_reason "stop", and is left out of the returned tokens.
            stopped = any(token in sampling_params.stop for token in generated)
            if stopped:
                generated = generated[
                    : min(generated.index(token) for token in sampling_params.stop if token in generated)
                ]
            logprobs = [
                float(next_logprobs(tokens + generated[:index])[token])
                for index, token in enumerate(generated)
            ]
            sequence = SimpleNamespace(
                tokens=generated,
                logprobs=logprobs,
                stop_reason="stop" if stopped else "length",
            )
            return SimpleNamespace(result=lambda: SimpleNamespace(sequences=[sequence]))
        self.scoring_calls += 1
        targets = target_prompt_logprobs.to_torch(pad_value=-1)
        scored = torch.zeros(targets.shape, dtype=torch.float32)
        for row, column in (targets >= 0).nonzero().tolist():
            scored[row, column] = next_logprobs(tokens[: row + 1])[targets[row, column]]
        return SimpleNamespace(
            result=lambda: SimpleNamespace(
                target_prompt_logprobs=types.TensorData.from_torch(scored)
            )
        )


class TrainingClient:
    def __init__(self, sampler):
        self.sampler = sampler
        self.losses = []
        self.gradients = []
        self.optim_params = []
        self.saved = []

    def get_tokenizer(self):
        return Tokenizer()

    def save_weights_and_get_sampling_client(self):
        return self.sampler

    def forward_backward_custom(self, data, loss_fn):
        logprobs_list = []
        for datum in data:
            tokens = datum.model_input.to_ints()
            targets = datum.loss_fn_inputs["target_tokens"].to_torch()
            rows = torch.stack([next_logprobs(tokens[: row + 1]) for row in range(len(tokens))])
            logprobs_list.append(
                rows.gather(1, targets).float().detach().requires_grad_(True)
            )
        loss, metrics = loss_fn(data, logprobs_list)
        loss.backward()
        self.losses.append(float(loss.detach()))
        self.gradients.extend(logprobs.grad for logprobs in logprobs_list)
        return SimpleNamespace(result=lambda: SimpleNamespace(metrics=metrics))

    def optim_step(self, params):
        self.optim_params.append(params)
        return SimpleNamespace(result=lambda: None)

    def save_state(self, name):
        self.saved.append(name)
        return SimpleNamespace(result=lambda: SimpleNamespace(path=f"tinker://run/{name}"))


class ServiceClient:
    def __init__(self, thinking_tokens=()):
        self.training = TrainingClient(Sampler(list(thinking_tokens)))
        self.created = None
        self.resumed_from = None

    def create_lora_training_client(self, base_model, rank, seed):
        self.created = (base_model, rank)
        return self.training

    def create_training_client_from_state_with_optimizer(self, path):
        self.resumed_from = path
        return self.training


MESSAGES = [{"role": "user", "content": "route"}]
ACTIONS = ["A", "B", "C", "D"]
LEASES = list(range(5, 61))


def runtime(
    out,
    thinking_budget=0,
    thinking_tokens=(),
    resume=False,
    service=None,
    update_chunk_tokens=131_072,
):
    service = service or ServiceClient(thinking_tokens)
    config = TinkerPolicyConfig(
        output_dir=Path(out),
        max_thinking_tokens=thinking_budget,
        resume=resume,
        update_chunk_tokens=update_chunk_tokens,
    )
    return TinkerPolicyRuntime(config, service), service


def sample(policy, seed=3):
    return policy.sample(
        parse_sample_request(
            {"messages": MESSAGES, "actions": ACTIONS, "leaseTurns": LEASES, "seed": seed}
        )
    )


def update_request(sampled, update_id="group-1", policy_version=0, old_shift=0.0):
    return parse_update_request(
        {
            "updateId": update_id,
            "policyVersion": policy_version,
            "decisions": [
                {
                    "messages": MESSAGES,
                    "actions": ACTIONS,
                    "leaseTurns": LEASES,
                    "completionTokenIds": sampled["completionTokenIds"],
                    "oldTokenLogprobs": [
                        value + old_shift for value in sampled["tokenLogprobs"]
                    ],
                    "thinkingTokenCount": sampled["thinkingTokenCount"],
                    "forcedThinkingSuffixTokenCount": sampled[
                        "forcedThinkingSuffixTokenCount"
                    ],
                    "advantage": 1.5,
                    "weight": 1.0,
                }
            ],
        }
    )


def exact_completion_logprob(context, completion_ids, choices):
    """The GPU constrained decoder's probability of one complete action."""
    total = 0.0
    for index, token in enumerate(completion_ids):
        allowed = choices.allowed_tokens(completion_ids[:index], eos_token_id=-1)
        scores = next_logprobs(context + completion_ids[:index])[allowed]
        total += float(scores[allowed.index(token)] - torch.logsumexp(scores, dim=0))
    return total


class TinkerPolicyRuntimeTest(unittest.TestCase):
    def test_samples_one_legal_action_from_the_exact_constrained_categorical(self) -> None:
        with tempfile.TemporaryDirectory() as out:
            policy, service = runtime(out)
            sampled = sample(policy)

        tokenizer = Tokenizer()
        choices = constrained_choices(tokenizer, ACTIONS, LEASES)
        self.assertIn(sampled["completion"], choices.completions)
        completion = json.loads(sampled["completion"])
        self.assertEqual(sampled["completion"], json.dumps(completion, separators=(",", ":")))
        self.assertEqual(sampled["completionTokenIds"], tokenizer.encode(sampled["completion"]))
        prompt = Tokenizer().apply_chat_template(MESSAGES, True, True)
        self.assertAlmostEqual(
            sum(sampled["tokenLogprobs"]),
            exact_completion_logprob(prompt, sampled["completionTokenIds"], choices),
            places=5,
        )
        # 224 completions, but only the action letter and lease digits branch.
        self.assertLessEqual(service.training.sampler.scoring_calls, 3)
        self.assertEqual(sampled["policyVersion"], 0)

    def test_constrained_categorical_sums_to_one_over_every_completion(self) -> None:
        tokenizer = Tokenizer()
        choices = constrained_choices(tokenizer, ["A", "B"], [5, 10, 15])
        prompt = tokenizer.encode("route>")
        total = sum(
            math.exp(exact_completion_logprob(prompt, list(ids), choices))
            for ids in choices.token_ids
        )
        self.assertAlmostEqual(total, 1.0, places=6)

    def test_seed_determines_the_draw(self) -> None:
        with tempfile.TemporaryDirectory() as out:
            policy, _ = runtime(out)
            draws = [sample(policy, seed)["completion"] for seed in (1, 1, 2, 3, 4, 5)]
        self.assertEqual(draws[0], draws[1])
        self.assertGreater(len(set(draws)), 1)

    def test_thinking_forces_the_closer_with_zero_logprob(self) -> None:
        thinking = [ord(character) for character in "hmm"] + [THINK_END]
        with tempfile.TemporaryDirectory() as out:
            policy, _ = runtime(out, thinking_budget=16, thinking_tokens=thinking)
            sampled = sample(policy)

        self.assertEqual(sampled["reasoning"], "hmm")
        self.assertEqual(sampled["thinkingTokenCount"], 4)
        self.assertEqual(sampled["forcedThinkingSuffixTokenCount"], 1)
        self.assertEqual(sampled["completionTokenIds"][:4], thinking)
        self.assertEqual(sampled["tokenLogprobs"][3], 0.0)
        self.assertTrue(all(value < 0 for value in sampled["tokenLogprobs"][:3]))

    def test_exhausted_thinking_budget_gets_the_truncation_text(self) -> None:
        with tempfile.TemporaryDirectory() as out:
            policy, _ = runtime(out, thinking_budget=4, thinking_tokens=[ord("x")] * 10)
            sampled = sample(policy)

        forced = sampled["forcedThinkingSuffixTokenCount"]
        self.assertGreater(forced, 1)
        self.assertEqual(sampled["thinkingTokenCount"], 3 + forced)
        self.assertEqual(sampled["completionTokenIds"][sampled["thinkingTokenCount"] - 1], THINK_END)
        self.assertEqual(sampled["reasoning"], "xxx")

    def test_update_computes_the_gpu_clipped_grpo_loss(self) -> None:
        thinking = [ord(character) for character in "ok"] + [THINK_END]
        with tempfile.TemporaryDirectory() as out:
            policy, service = runtime(out, thinking_budget=8, thinking_tokens=thinking)
            sampled = sample(policy)
            request = update_request(sampled, old_shift=-0.05)
            result = policy.update(request)

        decision = request.decisions[0]
        prompt = Tokenizer().apply_chat_template(MESSAGES, True, True)
        reference = CompletionLogprobRequest(
            prompt,
            decision.completion_token_ids,
            constrained_choices(Tokenizer(), ACTIONS, LEASES),
            decision.thinking_token_count,
            decision.forced_thinking_suffix_token_count,
        )
        tokens = prompt + decision.completion_token_ids
        new = torch.stack(
            [
                _completion_token_logprob(
                    logits(tokens[: len(prompt) + index]), reference, index, 1.0
                )
                for index in range(len(decision.completion_token_ids))
            ]
        )
        expected, clipped = clipped_grpo_loss(
            new.float(),
            torch.tensor(decision.old_token_logprobs),
            decision.advantage,
            0.2,
            decision.thinking_token_count,
            decision.forced_thinking_suffix_token_count,
        )
        self.assertAlmostEqual(result["loss"], float(expected), places=4)
        self.assertAlmostEqual(result["clipFraction"], float(clipped))
        self.assertAlmostEqual(service.training.losses[0], float(expected), places=4)
        # Only completion rows carry gradient; the prompt and padding do not.
        gradient = service.training.gradients[0]
        touched = gradient.abs().sum(dim=1).nonzero().flatten().tolist()
        self.assertTrue(touched)
        self.assertGreaterEqual(min(touched), len(prompt) - 1)
        self.assertEqual(service.training.optim_params[0].learning_rate, 1e-5)
        self.assertEqual(result["policyVersion"], 1)
        self.assertEqual(result["checkpointPath"], "tinker://run/checkpoint-0001")

    def test_batched_update_accumulates_chunks_into_one_step(self) -> None:
        results = []
        for chunk_tokens in (131_072, 1):
            with tempfile.TemporaryDirectory() as out:
                policy, service = runtime(out, update_chunk_tokens=chunk_tokens)
                first, second = sample(policy, seed=3), sample(policy, seed=4)
                request = update_request(first, old_shift=-0.05)
                request = type(request)(
                    request.update_id,
                    request.policy_version,
                    [
                        request.decisions[0],
                        update_request(second, old_shift=0.05).decisions[0],
                    ],
                )
                results.append((policy.update(request), service.training))

        (whole, whole_client), (chunked, chunked_client) = results
        self.assertEqual(len(whole_client.losses), 1)
        self.assertEqual(len(chunked_client.losses), 2)
        self.assertEqual(len(chunked_client.optim_params), 1)
        self.assertAlmostEqual(sum(chunked_client.losses), whole_client.losses[0], places=5)
        self.assertAlmostEqual(chunked["loss"], whole["loss"], places=5)
        self.assertEqual(chunked["decisionCount"], 2)

    def test_sampling_keeps_serving_while_an_update_trains(self) -> None:
        import threading

        with tempfile.TemporaryDirectory() as out:
            policy, service = runtime(out)
            sampled = sample(policy)
            started, release = threading.Event(), threading.Event()
            original = service.training.forward_backward_custom

            def blocking_forward_backward(data, loss_fn):
                started.set()
                release.wait(timeout=10)
                return original(data, loss_fn)

            service.training.forward_backward_custom = blocking_forward_backward
            results = []
            updater = threading.Thread(
                target=lambda: results.append(policy.update(update_request(sampled)))
            )
            updater.start()
            self.assertTrue(started.wait(timeout=10))
            # The update is mid-training; sampling still answers from v0.
            self.assertEqual(sample(policy, seed=5)["policyVersion"], 0)
            release.set()
            updater.join(timeout=10)
            self.assertEqual(results[0]["policyVersion"], 1)
            self.assertEqual(sample(policy, seed=6)["policyVersion"], 1)

    def test_update_is_idempotent_versioned_and_resumable(self) -> None:
        with tempfile.TemporaryDirectory() as out:
            policy, service = runtime(out)
            sampled = sample(policy)
            first = policy.update(update_request(sampled))
            self.assertEqual(policy.update(update_request(sampled)), first)
            self.assertEqual(service.training.saved, ["checkpoint-0001"])
            with self.assertRaisesRegex(ValueError, "policy version mismatch"):
                policy.update(update_request(sampled, update_id="group-2"))
            self.assertEqual(sample(policy)["policyVersion"], 1)

            state = json.loads((Path(out) / STATE_FILE).read_text())
            self.assertEqual(state["checkpointPath"], "tinker://run/checkpoint-0001")
            with self.assertRaisesRegex(ValueError, "--resume"):
                runtime(out)
            resumed, resumed_service = runtime(out, resume=True)

        self.assertEqual(resumed_service.resumed_from, "tinker://run/checkpoint-0001")
        health = resumed.health()
        self.assertEqual(health["initialization"], "resumed_checkpoint")
        self.assertEqual(health["policyVersion"], 1)
        self.assertEqual(health["lastAppliedUpdate"], {"updateId": "group-1", "result": first})

    def test_rejects_completions_outside_the_menu(self) -> None:
        with tempfile.TemporaryDirectory() as out:
            policy, _ = runtime(out)
            sampled = sample(policy)
            sampled["completionTokenIds"] = Tokenizer().encode('{"action":"A","turns":99}')
            sampled["tokenLogprobs"] = [-0.1] * len(sampled["completionTokenIds"])
            with self.assertRaisesRegex(ValueError, "outside constrained choices"):
                policy.update(update_request(sampled))
            self.assertTrue(policy.health()["healthy"])


class LeaseMenuScaleTest(unittest.TestCase):
    def test_thousand_completion_menu_needs_only_branch_point_scoring(self) -> None:
        actions = ["".join(letters) for letters in itertools.product("ABCD", "ABCDE")][:18]
        leases = list(range(5, 61))
        with tempfile.TemporaryDirectory() as out:
            policy, service = runtime(out)
            sampled = policy.sample(
                parse_sample_request(
                    {"messages": MESSAGES, "actions": actions, "leaseTurns": leases, "seed": 9}
                )
            )
        self.assertEqual(len(actions) * len(leases), 1008)
        self.assertIn(json.loads(sampled["completion"])["turns"], leases)
        self.assertLessEqual(service.training.sampler.scoring_calls, 4)


if __name__ == "__main__":
    unittest.main()

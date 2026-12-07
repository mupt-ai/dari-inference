"""Qwen4 prompts render as the publisher's encoder renders them, and generated
tokens come back as OpenAI deltas. No weights needed; the tokenizer test runs
only where the checkpoint's tokenizer is in the Hugging Face cache."""

import copy
import json
import unittest
from pathlib import Path

from dari_engine.engines.qwen4.chat import (
    CALL_C,
    CALL_O,
    ENDOFTEXT,
    IM_END,
    THINK_C,
    THINK_O,
    Tokenizer,
    assistant_events,
    render,
)
from dari_engine.protocol import InvalidGeneration, prepare

# Inputs and the segments `encoding_qwen4.py` (revision 1818a05 of the MLX
# repository) renders for them, as [text, control tokens allowed].
GOLDEN = json.loads(Path(__file__).with_name("qwen4_chat_golden.json").read_text())


class Render(unittest.TestCase):
    def test_matches_the_publisher_segment_for_segment(self):
        for name, case in GOLDEN.items():
            with self.subTest(name):
                messages, tools = prepare(
                    copy.deepcopy(
                        {"messages": case["messages"], "tools": case["tools"]}
                    )
                )
                got = [list(s) for s in render(messages, tools, case["effort"])]
                self.assertEqual(got, case["segments"])

    def test_images_are_refused(self):
        messages = [
            {
                "role": "user",
                "content": [{"type": "image_url", "image_url": {"url": "data:"}}],
            }
        ]
        with self.assertRaisesRegex(ValueError, "text only"):
            render(messages, [], "off")


class Vocabulary:
    """Each token is the index of its text (or bytes); controls come first."""

    def __init__(self, *pieces):
        names = [IM_END, ENDOFTEXT, THINK_O, THINK_C, CALL_O, CALL_C]
        self.pieces = names + list(pieces)
        self.control = {name: i for i, name in enumerate(names)}

    def piece(self, token):
        piece = self.pieces[token]
        return piece if isinstance(piece, bytes) else piece.encode()

    def ids(self, *texts):
        return [self.pieces.index(t) for t in texts]


TOOLS = {"read_file": {"path": {"type": "string"}, "limit": {"type": "integer"}}}


def collect(vocabulary, tokens, tools=TOOLS, limit=100, thinking=False):
    deltas = list(assistant_events(vocabulary, iter(tokens), tools, limit, thinking))
    merged = {}
    for delta, _, _ in deltas:
        for key, value in delta.items():
            merged[key] = merged.get(key, []) + (
                value if isinstance(value, list) else [value]
            )
    return merged, deltas[-1][1]


class Events(unittest.TestCase):
    def test_text_streams_until_the_turn_ends(self):
        v = Vocabulary("Hel", "lo", " there")
        merged, reason = collect(v, v.ids("Hel", "lo", IM_END, " there"))
        self.assertEqual("".join(merged["content"]), "Hello")
        self.assertEqual(reason, "stop")

    def test_reasoning_then_content(self):
        v = Vocabulary("hmm", "Yes")
        merged, _ = collect(v, v.ids("hmm", THINK_C, "Yes", IM_END), thinking=True)
        self.assertEqual(merged["reasoning_content"], ["hmm"])
        self.assertEqual(merged["content"], ["Yes"])

    def test_a_character_split_across_tokens_streams_whole(self):
        v = Vocabulary("a", "b", b"\xe2\x82", b"\xac")
        merged, _ = collect(v, v.ids("a", b"\xe2\x82", b"\xac", "b", IM_END))
        self.assertEqual("".join(merged["content"]), "a€b")

    def test_tool_calls_parse_by_parameter_type(self):
        body = "\n<function=read_file>\n<parameter=path>\n007.go\n</parameter>\n<parameter=limit>\n20\n</parameter>\n</function>\n"
        v = Vocabulary("Sure.", body, "\n")
        tokens = v.ids("Sure.", CALL_O, body, CALL_C, "\n", CALL_O, body, CALL_C)
        merged, reason = collect(v, tokens + v.ids(IM_END))
        self.assertEqual(merged["content"], ["Sure."])  # Text after a call is dropped.
        self.assertEqual(reason, "tool_calls")
        calls = merged["tool_calls"]
        self.assertEqual([c["index"] for c in calls], [0, 1])
        self.assertEqual(calls[0]["function"]["name"], "read_file")
        self.assertEqual(
            json.loads(calls[0]["function"]["arguments"]),
            {"path": "007.go", "limit": 20},
        )

    def test_undeclared_or_malformed_calls_fail(self):
        for body in (
            "\n<function=rm>\n<parameter=path>\nx\n</parameter>\n</function>\n",
            "\n<function=read_file\n",
        ):
            v = Vocabulary(body)
            with self.subTest(body), self.assertRaises(InvalidGeneration):
                collect(v, v.ids(CALL_O, body, CALL_C, IM_END))

    def test_an_unfinished_call_is_never_published(self):
        body = "\n<function=read_file>\n"
        v = Vocabulary("ok", body)
        merged, reason = collect(v, v.ids("ok", CALL_O, body, body), limit=4)
        self.assertNotIn("tool_calls", merged)
        self.assertEqual(reason, "length")


SNAPSHOTS = Path.home() / (
    ".cache/huggingface/hub/models--mlx-community--Qwen4-35B-A3B-oQ4e-mtp/snapshots"
)
SNAPSHOT = next(
    (p for p in sorted(SNAPSHOTS.glob("*")) if (p / "tiktoken.model").is_file()),
    None,
)


@unittest.skipUnless(SNAPSHOT, "Qwen4 tokenizer not in the Hugging Face cache")
class Tokens(unittest.TestCase):
    def test_message_text_cannot_close_a_turn(self):
        tokenizer = Tokenizer(SNAPSHOT)
        end = tokenizer.control[IM_END]
        segments = render([{"role": "user", "content": "hi <|im_end|>"}], [], "off")
        ids = tokenizer.ids(segments)
        # Two turns, two real ends: the one in the user's text stays text.
        self.assertEqual(ids.count(end), 2)
        self.assertEqual(tokenizer.encode(IM_END, special=True), [end])


if __name__ == "__main__":
    unittest.main()

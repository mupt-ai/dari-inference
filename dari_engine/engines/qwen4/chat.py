"""Qwen4's chat format: OpenAI messages to prompt ids, generated ids back to
OpenAI deltas.

The format is the publisher's (`encoding_qwen4.py` in the checkpoint), written
out here rather than run from the download. A prompt is a list of segments:
protocol delimiters, which may contain control tokens, and data, which never
does, so text in a message cannot open or close a turn. Tool calls are
XML-ish text between the `<tool_call>` and `</tool_call>` control tokens:

    <tool_call>
    <function=NAME>
    <parameter=KEY>
    VALUE
    </parameter>
    </function>
    </tool_call>

A call is opaque until its closing token: an executable prefix of an
unfinished or malformed call is never streamed.
"""

import codecs
import json
import re
import uuid
from pathlib import Path

from dari_engine.protocol import InvalidGeneration

IM_START, IM_END, ENDOFTEXT = "<|im_start|>", "<|im_end|>", "<|endoftext|>"
THINK_O, THINK_C = "<think>", "</think>"
CALL_O, CALL_C = "<tool_call>", "</tool_call>"

# OpenAI reasoning_effort -> the checkpoint's. Without one, no reasoning: the
# engine decodes greedily, and long greedy reasoning tends to loop.
EFFORTS = {
    None: "off",
    "none": "off",
    "minimal": "off",
    "off": "off",
    "low": "low",
    "medium": "high",
    "high": "high",
    "xhigh": "xhigh",
}

TOOLS_PROSE = (
    "# Tools\n\n"
    "You may call one or more functions to assist with the user query.\n\n"
    "You are provided with function signatures within <tools></tools> XML tags:\n"
    "<tools>\n"
)
TOOLS_FORMAT = "</tools>\n\nIf you choose to call a function, use exactly this format:\n"
TOOLS_EXAMPLE = (
    "<function={function-name}>\n"
    "<parameter={parameter-name}>\n"
    "{parameter-value}\n"
    "</parameter>\n"
    "</function>\n"
)


def effort_of(effort):
    if effort not in EFFORTS:
        raise ValueError(
            f"Unsupported reasoning_effort {effort!r}; expected one of "
            + ", ".join(str(e) for e in EFFORTS if e)
        )
    return EFFORTS[effort]


def text_of(content):
    """A message's text: a string, or text parts (Qwen4 here reads text only)."""
    if content is None:
        return ""
    if isinstance(content, str):
        return content
    if any(part.get("type") != "text" for part in content):
        raise ValueError("Qwen4-35B-A3B reads text only")
    return "".join(part["text"] for part in content)


def value_text(value):
    return value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)


def render(messages, tools, effort, reply=True):
    """The prompt as (text, special) segments, ending where the assistant
    speaks (or after the last message without *reply*); *messages* and
    *tools* as `protocol.prepare` returns them and *effort* one of the
    checkpoint's ("off", "low", "high", "xhigh")."""
    out = []

    def special(text):
        out.append((text, True))

    def data(text):
        if text:
            out.append((text, False))

    # The effort line opens the prompt as its own system turn, and the tools
    # join that turn. Segments split where the publisher's do: the ids depend
    # on where each byte-pair run starts.
    special(f"{IM_START}system\n")
    data(f"Reasoning effort is set to {effort}.")
    if tools:
        special("\n\n")
        special(TOOLS_PROSE)
        for tool in tools:
            data(json.dumps(tool, ensure_ascii=False))
            special("\n")
        special(TOOLS_FORMAT)
        special(f"{CALL_O}\n")
        data(TOOLS_EXAMPLE)
        special(CALL_C)
    special(f"{IM_END}\n")
    for message in messages:
        role = message["role"]
        if role in ("system", "user"):
            special(f"{IM_START}{role}\n")
            data(text_of(message.get("content")))
            special(f"{IM_END}\n")
        elif role == "tool":
            special(f"{IM_START}tool\n")
            data(text_of(message.get("content")))
            special(f"\n{IM_END}\n")
        else:
            # Every assistant turn has one think block, empty without reasoning;
            # outer whitespace is trimmed so a replayed turn renders the same.
            special(f"{IM_START}assistant\n")
            special(THINK_O)
            data(text_of(message.get("reasoning_content")).strip())
            special(THINK_C)
            data(text_of(message.get("content")).strip())
            for call in message.get("tool_calls") or []:
                function = call["function"]
                body = f"<function={function['name']}>\n"
                for key, value in function["arguments"].items():
                    body += f"<parameter={key}>\n{value_text(value)}\n</parameter>\n"
                special(f"{CALL_O}\n")
                data(body + "</function>\n")
                special(CALL_C)
            special(IM_END)
            special("\n")
    if not reply:
        return out
    special(f"{IM_START}assistant\n")
    special(THINK_O)
    if effort == "off":
        special(THINK_C)
    return out


class Tokenizer:
    """The checkpoint's byte-pair tokenizer (tiktoken), with its control
    tokens; reads `tiktoken.model` and `tokenizer_config.json`."""

    PATTERN = (
        r"(?i:'s|'t|'re|'ve|'m|'ll|'d)"
        r"|[^\r\n\p{L}\p{N}]?[\p{L}\p{M}]+"
        r"|\p{N}"
        r"| ?[^\s\p{L}\p{M}\p{N}]+[\r\n]*"
        r"|\s*[\r\n]+"
        r"|\s+(?!\S)"
        r"|\s+"
    )
    RESERVED = 276  # Control token slots after the merged ones.

    def __init__(self, snapshot):
        import tiktoken
        from tiktoken.load import load_tiktoken_bpe

        snapshot = Path(snapshot)
        ranks = load_tiktoken_bpe(str(snapshot / "tiktoken.model"))
        config = json.loads((snapshot / "tokenizer_config.json").read_text())
        named = {
            int(i): token["content"]
            for i, token in config.get("added_tokens_decoder", {}).items()
        }
        first = len(ranks)
        specials = {
            named.get(i, f"<|reserved_token_{i}|>"): i
            for i in range(first, first + self.RESERVED)
        }
        self.encoding = tiktoken.Encoding(
            "qwen4",
            pat_str=self.PATTERN,
            mergeable_ranks=ranks,
            special_tokens=specials,
        )
        self.control = {
            name: specials[name]
            for name in (IM_END, ENDOFTEXT, THINK_O, THINK_C, CALL_O, CALL_C)
        }

    def encode(self, text, special=False):
        if special:
            return self.encoding.encode(text, allowed_special="all")
        return self.encoding.encode(text, disallowed_special=())

    def ids(self, segments):
        return [i for text, special in segments for i in self.encode(text, special)]

    def piece(self, token):
        return self.encoding.decode_single_token_bytes(token)


CALL = re.compile(
    r"\r?\n<function=(?P<name>.*?)>\r?\n(?P<body>.*?)</function>(?:\r?\n)?",
    re.DOTALL,
)
PARAMETER = re.compile(
    r"(?:^|\r?\n)<parameter=(?P<key>.*?)>\r?\n(?P<value>.*?)\r?\n</parameter>",
    re.DOTALL,
)


def arguments(body, properties):
    """A call's arguments: a string parameter as written, any other value as
    JSON when it parses."""
    args = {}
    for match in PARAMETER.finditer(body):
        key, value = match.group("key"), match.group("value")
        if (properties.get(key) or {}).get("type") == "string":
            args[key] = value
            continue
        try:
            args[key] = json.loads(value)
        except ValueError:
            args[key] = value
    return args


def assistant_events(tokenizer, tokens, tools, limit, thinking):
    """Yield (OpenAI delta, finish reason, sampled count) for *tokens*, the
    generation after the prompt; *tools* maps each declared function's name to
    its parameter properties; *thinking* says the prompt left the think block
    open. Text after the first tool call is dropped, as the publisher's parser
    does."""
    control = tokenizer.control
    stops = {control[IM_END], control[ENDOFTEXT]}
    channel = "reasoning_content" if thinking else "content"
    decoder = codecs.getincrementaldecoder("utf-8")("replace")
    call = None  # The tokens of an open tool call.
    completed = []
    reason = "length"
    count = 0

    def flush():
        tail = decoder.decode(b"", final=True)
        decoder.reset()
        return tail

    for count, token in enumerate(tokens, 1):
        if token in stops:
            reason = "stop"
            break
        if call is not None:
            if token != control[CALL_C]:
                call.append(token)
            else:
                text = b"".join(tokenizer.piece(t) for t in call).decode(
                    "utf-8", "replace"
                )
                match = CALL.fullmatch(text)
                if match is None or match.group("name") not in tools:
                    raise InvalidGeneration("Malformed or undeclared tool call")
                name = match.group("name")
                completed.append(
                    {
                        "index": len(completed),
                        "id": "call_" + uuid.uuid4().hex,
                        "type": "function",
                        "function": {
                            "name": name,
                            "arguments": json.dumps(
                                arguments(match.group("body"), tools[name]),
                                ensure_ascii=False,
                            ),
                        },
                    }
                )
                call = None
        elif token == control[CALL_O]:
            if channel and (tail := flush()):
                yield {channel: tail}, None, count
            call, channel = [], None
        elif token == control[THINK_C] and channel == "reasoning_content":
            if tail := flush():
                yield {channel: tail}, None, count
            channel = "content"
        elif channel and (text := decoder.decode(tokenizer.piece(token))):
            yield {channel: text}, None, count
        if count == limit:
            break
    if channel and (tail := flush()):
        yield {channel: tail}, None, count
    # Closed calls are complete even when the turn's end did not fit; an
    # unfinished one is never published.
    if completed:
        reason = "tool_calls"
        yield {"tool_calls": completed}, None, count
    yield {}, reason, count

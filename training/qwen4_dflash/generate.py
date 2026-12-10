"""Text for training a Qwen4 draft model: what the target itself says, in the
prompts this engine serves.

    python -m training.qwen4_dflash.generate SERVER SNAPSHOT OUT [--agent N]
        [--code N] [--edit N] [--chat N] [--calls N] [--repos DIR] [--jobs N]

A block draft is trained on the target's own continuations: its acceptance on
text the target did not write plateaus far below. SERVER is an OpenAI
completions endpoint over the target (vLLM: `vllm serve Qwen/Qwen4-35B-A3B-FP8`),
asked with token ids, so every prompt is the one this engine would build
(`engines/qwen4/chat.py`) and every answer the target's own tokens after it.

The kinds, each a JSONL file under OUT of `{"kind", "ids", "spans"}` (the
whole sequence and the [start, end) ranges the target wrote):

- agent: a coding agent's loop over a repository under --repos with one of
  three tool sets (the shapes of pi's, Claude Code's and a plain one). Tool
  calls run for real, shell commands in a container without network.
- code: programming tasks the target itself proposed, answered without tools.
- edit: a file of a repository and a change to make to it.
- chat: questions and writing tasks the target proposed.
- calls: one request against a few of forty everyday tools.
"""

import argparse
import asyncio
import json
import random
import re
import shutil
import subprocess
import tempfile
from pathlib import Path

import httpx

from dari_engine.engines.qwen4.chat import Tokenizer, assistant_events, render
from dari_engine.protocol import InvalidGeneration

parser = argparse.ArgumentParser()
parser.add_argument("server")
parser.add_argument("snapshot")
parser.add_argument("out", type=Path)
for kind, count in (("agent", 0), ("code", 0), ("edit", 0), ("chat", 0), ("calls", 0)):
    parser.add_argument(f"--{kind}", type=int, default=count)
parser.add_argument(
    "--repos", type=Path, help="checkouts the agent and edit kinds read"
)
parser.add_argument("--jobs", type=int, default=48)
parser.add_argument("--seed", type=int, default=0)
parser.add_argument(
    "--context", type=int, default=20000, help="tokens a prompt may run to"
)
parser.add_argument(
    "--greedy-ratio",
    type=float,
    default=0.5,
    help="fraction of conversations generated greedily",
)
args = parser.parse_args()

tokenizer = Tokenizer(args.snapshot)
STOPS = [tokenizer.control["<|im_end|>"], tokenizer.control["<|endoftext|>"]]
client = httpx.AsyncClient(timeout=1800, limits=httpx.Limits(max_connections=256))
gate = asyncio.Semaphore(args.jobs)  # Requests to the server at once.
# Conversations at once: each agent's holds a copy of its repository and runs
# its shell commands in a container, so they cannot all start together.
running = asyncio.Semaphore(2 * args.jobs)
rng = random.Random(args.seed)


async def complete(prompt, limit, thinking, greedy):
    """The target's tokens after `prompt`, its end-of-turn token included
    when it got there."""
    # The publisher's sampling for each mode, or the likeliest token.
    sampling = (
        {"temperature": 0}
        if greedy
        else {"temperature": 1.0, "top_p": 0.95, "top_k": 20}
        if thinking
        else {"temperature": 0.7, "top_p": 0.8, "top_k": 20}
    )
    body = {
        "model": "q4",
        "prompt": prompt,
        "max_tokens": limit,
        "stop_token_ids": STOPS,
        "skip_special_tokens": False,
        "return_token_ids": True,
        **sampling,
    }
    async with gate:
        reply = (await client.post(args.server + "/v1/completions", json=body)).json()
    choice = reply["choices"][0]
    ids = list(choice["token_ids"])
    if choice["finish_reason"] == "stop" and (not ids or ids[-1] not in STOPS):
        ids.append(STOPS[0])
    return ids


def parsed(ids, tools, thinking):
    """The assistant message `ids` spell, as a client would send it back."""
    properties = {
        t["function"]["name"]: t["function"]["parameters"].get("properties", {})
        for t in tools
    }
    message = {"role": "assistant", "content": "", "reasoning_content": ""}
    for delta, _, _ in assistant_events(
        tokenizer, iter(ids), properties, len(ids), thinking
    ):
        for key in ("content", "reasoning_content"):
            message[key] += delta.get(key, "")
        for call in delta.get("tool_calls", []):
            call["function"]["arguments"] = json.loads(call["function"]["arguments"])
            message.setdefault("tool_calls", []).append(call)
    return message


async def answer(messages, tools, effort, limit, greedy):
    """(the prompt's ids, the target's ids after it) for a conversation."""
    prompt = tokenizer.ids(render(messages, tools, effort))
    return prompt, await complete(prompt, limit, effort != "off", greedy)


def record(kind, turns, **meta):
    """One training sequence from a conversation's turns, each (prompt ids,
    answer ids): the last prompt and answer, with the earlier answers marked
    where the later prompt repeats them token for token (a prompt renders an
    answer again from its message, which can differ from what was said)."""
    prompt, said = turns[-1]
    ids = prompt + said
    spans = [
        [len(before), len(before) + len(out)]
        for before, out in turns
        if ids[len(before) : len(before) + len(out)] == out
    ]
    return {"kind": kind, "ids": ids, "spans": spans, "turns": len(turns), **meta}


# Tool sets a coding agent brings, by the operation each tool performs.
TOOLS = {
    "pi": {
        "read": ("read", "Read the contents of a file.", {"path": "string", "offset": "integer", "limit": "integer"}, ["path"]),
        "write": ("write", "Write content to a file, creating it or overwriting it.", {"path": "string", "content": "string"}, ["path", "content"]),
        "edit": ("edit", "Replace an exact piece of text in a file.", {"path": "string", "oldText": "string", "newText": "string"}, ["path", "oldText", "newText"]),
        "bash": ("bash", "Run a bash command in the working directory.", {"command": "string"}, ["command"]),
    },
    "claude": {
        "Read": ("read", "Reads a file from the local filesystem.", {"file_path": "string", "offset": "integer", "limit": "integer"}, ["file_path"]),
        "Write": ("write", "Writes a file to the local filesystem.", {"file_path": "string", "content": "string"}, ["file_path", "content"]),
        "Edit": ("edit", "Performs exact string replacements in files.", {"file_path": "string", "old_string": "string", "new_string": "string"}, ["file_path", "old_string", "new_string"]),
        "Bash": ("bash", "Executes a bash command.", {"command": "string", "description": "string"}, ["command"]),
        "Grep": ("grep", "Searches file contents with a regular expression.", {"pattern": "string", "path": "string"}, ["pattern"]),
        "Glob": ("glob", "Finds files by a glob pattern.", {"pattern": "string"}, ["pattern"]),
    },
    "plain": {
        "read_file": ("read", "Read a file.", {"path": "string"}, ["path"]),
        "list_dir": ("list", "List a directory.", {"path": "string"}, ["path"]),
        "grep": ("grep", "Search files for a regular expression.", {"pattern": "string", "path": "string"}, ["pattern"]),
        "edit_file": ("edit", "Replace text in a file.", {"path": "string", "old": "string", "new": "string"}, ["path", "old", "new"]),
        "write_file": ("write", "Write a file.", {"path": "string", "content": "string"}, ["path", "content"]),
        "run": ("bash", "Run a shell command.", {"command": "string"}, ["command"]),
    },
}  # fmt: skip
SYSTEMS = [
    "You are a coding agent working in the repository at the current directory. "
    "Use the tools to inspect files before you answer or change anything. Be concise.",
    "You are an expert software engineer pairing with a developer in their terminal.\n\n"
    "# Guidelines\n- Read the relevant code before proposing changes.\n- Prefer small, "
    "focused edits over rewrites.\n- Run commands to check your work when that is cheap.\n"
    "- When you are done, summarize what you found or changed in a few sentences.",
    "You are an interactive CLI tool that helps users with software engineering tasks.\n\n"
    "IMPORTANT: Never guess at file contents. Look first.\n\n# Tone and style\nKeep "
    "responses short: they are shown in a terminal. Use GitHub-flavored markdown.\n\n"
    "# Doing tasks\n1. Search the codebase to understand the task.\n2. Implement the "
    "solution with the tools available.\n3. Verify it if you can.\n\n# Tool usage\nCall "
    "several tools in one turn when the calls are independent.",
    "You are a senior software engineer helping a teammate deeply understand and work "
    "in this repository. Inspect the relevant files with your tools before answering. "
    "When asked to explain a subsystem or design, give a thorough, well-structured "
    "walkthrough referencing exact file paths, functions, and control flow. When asked "
    "to implement or refactor code, write clean, complete code and tests.",
    "You are an autonomous coding agent operating in the repository root. Use the "
    "provided tools to read files, search for definitions, edit or write code, and run "
    "verification commands. Explain your findings and changes clearly in markdown.",
]
LIMIT = 12000  # Characters a tool result runs to.


def schema(tools):
    return [
        {
            "type": "function",
            "function": {
                "name": name,
                "description": description,
                "parameters": {
                    "type": "object",
                    "properties": {k: {"type": v} for k, v in properties.items()},
                    "required": required,
                },
            },
        }
        for name, (_, description, properties, required) in tools.items()
    ]


class Checkout:
    """A repository an agent works in: the shared checkout until it changes
    something, then a copy of its own."""

    def __init__(self, source):
        self.source, self.root, self.own = source, source, None

    def path(self, name):
        path = (self.root / str(name).removeprefix("/work/")).resolve()
        if path != self.root.resolve() and self.root.resolve() not in path.parents:
            raise ValueError("path is outside the repository")
        return path

    def mine(self):
        if self.own is None:
            self.own = tempfile.mkdtemp(prefix="agent-")
            self.root = Path(self.own) / "work"
            shutil.copytree(self.source, self.root, symlinks=True)

    def close(self):
        if self.own:
            shutil.rmtree(self.own, ignore_errors=True)

    async def shell(self, command, writes=True):
        if writes:
            self.mine()
        mount = f"{self.root.resolve()}:/work" + ("" if writes else ":ro")
        run = [
            "sudo", "-n", "docker", "run", "--rm", "--network", "none", "--memory", "2g",
            "--cpus", "2", "--pids-limit", "256", "-v", mount, "-w", "/work",
            "python:3.12", "timeout", "20", "bash", "-lc", command,
        ]  # fmt: skip
        process = await asyncio.create_subprocess_exec(
            *run, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT
        )
        try:
            out, _ = await asyncio.wait_for(process.communicate(), 60)
        except asyncio.TimeoutError:
            process.kill()
            return "Command timed out."
        text = out.decode("utf-8", "replace")
        if process.returncode:
            text += f"\n(exit code {process.returncode})"
        return text or "(no output)"

    async def run(self, operation, a):
        """A tool call's result, as text."""
        value = lambda *names: next((a[n] for n in names if n in a), None)  # noqa: E731
        try:
            if operation == "bash":
                return await self.shell(str(value("command")))
            if operation == "read":
                lines = (
                    self.path(value("path", "file_path"))
                    .read_text("utf-8", "replace")
                    .splitlines()
                )
                start = max(int(value("offset") or 1) - 1, 0)
                lines = lines[start : start + int(value("limit") or 400)]
                return "\n".join(
                    f"{start + i + 1}\t{line}" for i, line in enumerate(lines)
                )
            if operation == "list":
                entries = sorted(self.path(value("path") or ".").iterdir())
                return "\n".join(
                    e.name + "/" * e.is_dir() for e in entries if e.name != ".git"
                )
            if operation == "glob":
                found = sorted(
                    str(p.relative_to(self.root))
                    for p in self.root.glob(str(value("pattern")))
                )
                return "\n".join(found[:200]) or "No files found."
            if operation == "grep":
                where = str(value("path") or ".")
                self.path(where)
                found = await self.shell(
                    "grep -rnE --exclude-dir=.git -- "
                    + shell_quote(str(value("pattern")))
                    + " "
                    + shell_quote(where)
                    + " | head -80",
                    writes=False,
                )
                return found
            if operation == "write":
                self.mine()
                path = self.path(value("path", "file_path"))
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(str(value("content")))
                return f"Wrote {path.relative_to(self.root)}."
            if operation == "edit":
                self.mine()
                path = self.path(value("path", "file_path"))
                text, old = path.read_text(), str(value("oldText", "old_string", "old"))
                if text.count(old) != 1:
                    return f"Found {text.count(old)} occurrences of the old text: it must occur exactly once."
                path.write_text(
                    text.replace(old, str(value("newText", "new_string", "new")))
                )
                return f"Edited {path.relative_to(self.root)}."
        except Exception as error:  # A tool's failure is a result the agent reads.
            return f"Error: {error}"
        return "Error: unknown tool"


def shell_quote(text):
    return "'" + text.replace("'", "'\\''") + "'"


def tree(root, most=250):
    files = subprocess.run(
        ["git", "-C", str(root), "ls-files"], capture_output=True, text=True
    ).stdout.splitlines()
    rng_local = random.Random(str(root))
    if len(files) > most:
        files = sorted(rng_local.sample(files, most))
    return "\n".join(files)


async def proposals(ask, count):
    """`count` or so single-line tasks the target proposes, one a line."""
    _, said = await answer([{"role": "user", "content": ask}], [], "off", 4000, False)
    text = b"".join(tokenizer.piece(t) for t in said if t not in STOPS).decode(
        "utf-8", "replace"
    )
    lines = [
        re.sub(r"^\s*(\d+[.)]|[-*])\s*", "", line).strip() for line in text.splitlines()
    ]
    return [
        line
        for line in lines
        if len(line) > 25 and not line.endswith(":") and not line.startswith("```")
    ][:count]


async def agent(repo, task, style, system, effort, greedy):
    tools = TOOLS[style]
    declared = schema(tools)
    checkout = Checkout(repo)
    messages = [
        {"role": "system", "content": system},
        {"role": "user", "content": task},
    ]
    turns = []
    try:
        for _ in range(14):
            prompt, said = await answer(messages, declared, effort, 2500, greedy)
            if len(prompt) + len(said) > args.context:
                break
            turns.append((prompt, said))
            try:
                message = parsed(said, declared, effort != "off")
            except InvalidGeneration:
                break
            messages.append(message)
            calls = message.get("tool_calls")
            if not calls or said[-1] not in STOPS:
                break
            for call in calls:
                result = await checkout.run(
                    tools[call["function"]["name"]][0], call["function"]["arguments"]
                )
                messages.append(
                    {
                        "role": "tool",
                        "tool_call_id": call["id"],
                        "content": result[:LIMIT],
                    }
                )
    finally:
        checkout.close()
    if turns:
        return record(
            "agent", turns, repo=repo.name, style=style, effort=effort, greedy=greedy
        )


async def single(kind, messages, tools, effort, greedy, limit=1500, **meta):
    prompt, said = await answer(messages, tools, effort, limit, greedy)
    if len(prompt) + len(said) <= args.context:
        return record(kind, [(prompt, said)], effort=effort, greedy=greedy, **meta)


LANGUAGES = ["Python", "TypeScript", "JavaScript", "Go", "Rust", "Java", "C++", "C", "SQL", "Bash", "Swift", "Kotlin", "Ruby", "C#"]  # fmt: skip
TOPICS = [
    "string processing", "data structures", "file and path handling", "HTTP clients and servers",
    "command-line tools", "concurrency", "parsing and serialization", "unit tests", "date and time",
    "numerical code", "database access", "caching", "error handling", "small algorithms",
    "text user interfaces", "configuration loading", "logging", "recursion", "streaming data",
    "refactoring a given snippet", "explaining a given snippet", "fixing a bug in a given snippet",
]  # fmt: skip
CHATS = [
    "everyday how-to questions", "science explained simply", "history", "personal finance",
    "cooking", "travel planning", "career and workplace advice", "health and fitness basics",
    "math word problems", "writing an email or message", "summarizing a pasted passage",
    "comparing two options", "brainstorming lists of ideas", "product and business questions",
    "explaining a technical concept to a beginner", "short stories and poems",
    "translation and grammar", "step-by-step plans", "structured output such as JSON or tables",
    "trivia and definitions",
    "detailed plain-English step-by-step explanations of how real-world infrastructure or machines work",
    "deep technical prose explaining computer systems, networking, databases, compilers, or GPUs",
    "long numbered or bulleted lists of common items, principles, checklists, or examples",
    "thorough architectural comparisons and tradeoff analyses in markdown",
    "tutorials and comprehensive guides for learning a skill or tool",
]  # fmt: skip
CODE_FILE_ASKS = [
    "Explain how this module works end to end, including its main data structures, control flow, and edge cases.",
    "Review this file for bugs, subtle edge cases, or performance issues. Explain each finding and show the fixed code.",
    "Write thorough unit tests covering the main functions and edge cases in this file.",
    "Rewrite the most complex function in this file to be clearer and better documented, and add docstrings to its helpers. Show the rewritten functions.",
    "Propose and implement a small, clean extension or helper for this module that fits its existing style. Show the new code and explain how it integrates.",
]  # fmt: skip
CHANGES = [
    "Add type annotations (or tighten the types) throughout this file. Reply with the whole file.",
    "Add a short doc comment to every function that lacks one. Reply with the whole file.",
    "Rename the most poorly named identifiers to clearer ones. Reply with the whole file.",
    "Add input validation with clear error messages where arguments are used unchecked. Reply with the whole file.",
    "Refactor the longest function into smaller helpers without changing behavior. Show only the functions you changed or added.",
    "Find the most likely bug or edge case this file mishandles and fix it. Show the changed function and explain the fix in two sentences.",
    "Write unit tests for the main entry points of this file.",
    "Explain what this file does and how its pieces fit together.",
    "Add logging at the important steps. Reply with the whole file.",
    "Make this code more idiomatic for its language. Show only what you changed.",
]  # fmt: skip
EVERYDAY = [
    ("get_weather", "Get the current weather for a place.", {"location": "string", "unit": "string"}),
    ("search_web", "Search the web.", {"query": "string", "max_results": "integer"}),
    ("send_email", "Send an email.", {"to": "string", "subject": "string", "body": "string"}),
    ("create_event", "Create a calendar event.", {"title": "string", "start": "string", "end": "string", "attendees": "array"}),
    ("query_database", "Run a read-only SQL query.", {"sql": "string"}),
    ("get_stock_price", "Get the latest price of a stock.", {"symbol": "string"}),
    ("convert_currency", "Convert an amount between currencies.", {"amount": "number", "from": "string", "to": "string"}),
    ("translate", "Translate text.", {"text": "string", "target_language": "string"}),
    ("set_reminder", "Set a reminder.", {"text": "string", "time": "string"}),
    ("find_restaurants", "Find restaurants near a place.", {"location": "string", "cuisine": "string", "price": "string"}),
    ("book_flight", "Search flights.", {"origin": "string", "destination": "string", "date": "string"}),
    ("get_directions", "Get directions between two places.", {"origin": "string", "destination": "string", "mode": "string"}),
    ("create_ticket", "Create a support ticket.", {"title": "string", "description": "string", "priority": "string"}),
    ("lookup_order", "Look up an order by its id.", {"order_id": "string"}),
    ("calculate", "Evaluate a math expression.", {"expression": "string"}),
    ("fetch_url", "Fetch the text of a web page.", {"url": "string"}),
    ("list_files", "List files in cloud storage.", {"folder": "string"}),
    ("post_message", "Post a message to a chat channel.", {"channel": "string", "text": "string"}),
    ("get_news", "Get recent news on a topic.", {"topic": "string", "days": "integer"}),
    ("run_python", "Run a Python snippet and return its output.", {"code": "string"}),
]  # fmt: skip


def everyday(pick):
    return [
        {
            "type": "function",
            "function": {
                "name": name,
                "description": description,
                "parameters": {
                    "type": "object",
                    "properties": {k: {"type": v} for k, v in properties.items()},
                    "required": list(properties)[:1],
                },
            },
        }
        for name, description, properties in pick
    ]


def effort_for(roll):
    return "off" if roll < 0.6 else "low" if roll < 0.75 else "high"


async def gathered(name, jobs):
    """Run the jobs, writing each record as it comes."""
    args.out.mkdir(parents=True, exist_ok=True)
    done = 0

    async def capped(job):
        async with running:
            return await job

    with open(args.out / f"{name}.jsonl", "a") as out:
        for job in asyncio.as_completed([capped(job) for job in jobs]):
            try:
                row = await job
            except Exception as error:  # One conversation's failure is not the run's.
                print(f"{name}: {type(error).__name__}: {error}", flush=True)
                continue
            if row:
                out.write(json.dumps(row) + "\n")
                out.flush()
                done += 1
                if done % 100 == 0:
                    print(f"{name}: {done}", flush=True)
    print(f"{name}: {done} written", flush=True)


async def main():
    repos = (
        sorted(p for p in args.repos.iterdir() if (p / ".git").exists())
        if args.repos
        else []
    )
    if args.agent:
        per = -(-args.agent // len(repos))
        asks = [
            "Here are files of the repository `"
            + repo.name
            + "`:\n\n"
            + tree(repo)
            + "\n\n"
            f"Write {per + 10} different requests a developer might give a coding agent working in this "
            "repository. Mix: (1) deep architectural questions asking the agent to inspect several files "
            "and write a detailed prose explanation of how a subsystem works end-to-end, (2) code-heavy "
            "feature implementations, refactors, and unit test suites that require reading and editing "
            "multiple files, and (3) targeted bug fixes, investigations, and chores. Name real files or "
            "symbols in some and stay vague in others. Each request must be a single self-contained line "
            "with no numbering, nothing else."
            for repo in repos
        ]
        lists = await asyncio.gather(*(proposals(ask, per) for ask in asks))
        tasks = [(repo, task) for repo, some in zip(repos, lists) for task in some]
        jobs = [
            agent(
                repo,
                task,
                rng.choice(list(TOOLS)),
                rng.choice(SYSTEMS),
                effort_for(rng.random()),
                rng.random() < args.greedy_ratio,
            )
            for repo, task in tasks[: args.agent]
        ]
        await gathered("agent", jobs)
    if args.code:
        file_quota = args.code // 3 if repos else 0
        prompt_quota = args.code - file_quota
        jobs = []
        if prompt_quota:
            grid = [(language, topic) for language in LANGUAGES for topic in TOPICS]
            rng.shuffle(grid)
            per = 12
            batches_needed = -(-prompt_quota // per)
            chosen_grid = [grid[i % len(grid)] for i in range(batches_needed)]
            lists = await asyncio.gather(
                *(
                    proposals(
                        f"Write {per + 4} different {language} programming requests about {topic}, as a developer "
                        "would type them to an assistant: some concrete implementation tasks with clear requirements, "
                        "some algorithm or data-structure problems, some asking for idiomatic code with tests and "
                        "explanations. Every request must be a SINGLE self-contained line with no line breaks and "
                        "no reference to missing pasted code. One request a line, no numbering, nothing else.",
                        per,
                    )
                    for language, topic in chosen_grid
                )
            )
            tasks = [task for some in lists for task in some]
            jobs += [
                single(
                    "code",
                    [{"role": "user", "content": task}],
                    [],
                    effort_for(rng.random()),
                    rng.random() < args.greedy_ratio,
                    2000,
                )
                for task in tasks[:prompt_quota]
            ]
        if file_quota:
            code_files = [
                path
                for repo in repos
                for path in repo.rglob("*")
                if path.suffix
                in (".py", ".ts", ".js", ".go", ".rs", ".tsx", ".java", ".c", ".rb")
                and ".git" not in path.parts
                and 800 < path.stat().st_size < 10000
            ]
            if not code_files:
                print("code: no source files in the size window; no file prompts", flush=True)
            for path in rng.choices(code_files, k=file_quota) if code_files else []:
                ask = (
                    f"Here is `{path.name}`:\n\n```\n"
                    f"{path.read_text('utf-8', 'replace')}\n```\n\n"
                    f"{rng.choice(CODE_FILE_ASKS)}"
                )
                jobs.append(
                    single(
                        "code",
                        [{"role": "user", "content": ask}],
                        [],
                        effort_for(rng.random()),
                        rng.random() < args.greedy_ratio,
                        2000,
                    )
                )
        await gathered("code", jobs)
    if args.edit:
        files = [
            path
            for repo in repos
            for path in repo.rglob("*")
            if path.suffix
            in (".py", ".ts", ".js", ".go", ".rs", ".tsx", ".java", ".c", ".rb")
            and ".git" not in path.parts
            and 800 < path.stat().st_size < 9000
        ]
        jobs = []
        if not files:
            print("edit: no source files in the size window; no edits", flush=True)
        picked = (
            rng.sample(files, args.edit)
            if args.edit <= len(files)
            else rng.choices(files, k=args.edit) if files else []
        )
        for path in picked:
            ask = f"`{path.name}`:\n\n```\n{path.read_text('utf-8', 'replace')}\n```\n\n{rng.choice(CHANGES)}"
            jobs.append(
                single(
                    "edit",
                    [{"role": "user", "content": ask}],
                    [],
                    effort_for(rng.random()),
                    rng.random() < args.greedy_ratio,
                    3000,
                )
            )
        await gathered("edit", jobs)
    if args.chat:
        per = 15
        topics = [rng.choice(CHATS) for _ in range(-(-args.chat // per))]
        lists = await asyncio.gather(
            *(
                proposals(
                    f"Write {per + 4} different messages people might send an AI assistant about {topic}: "
                    "favor requests that invite substantive, detailed, well-structured answers (explanations, "
                    "step-by-step walkthroughs, lists, comparisons, guides, or essays) rather than one-word "
                    "answers. Every message must be a SINGLE self-contained line with no line breaks and no "
                    "missing pasted passages. One message a line, no numbering, nothing else.",
                    per,
                )
                for topic in topics
            )
        )
        tasks = [task for some in lists for task in some]
        jobs = [
            single(
                "chat",
                [{"role": "user", "content": task}],
                [],
                effort_for(rng.random()),
                rng.random() < args.greedy_ratio,
                2000,
            )
            for task in tasks[: args.chat]
        ]
        await gathered("chat", jobs)
    if args.calls:
        per = 15
        picks = [
            rng.sample(EVERYDAY, rng.randint(2, 6))
            for _ in range(-(-args.calls // per))
        ]
        lists = await asyncio.gather(
            *(
                proposals(
                    "An assistant has these tools: "
                    + ", ".join(f"{n} ({d})" for n, d, _ in pick)
                    + ". "
                    f"Write {per + 3} different things a user might ask it; most need one or two of the "
                    "tools, a few need none. Every request must be a single self-contained line, "
                    "no numbering, nothing else.",
                    per,
                )
                for pick in picks
            )
        )
        tasks = [(pick, task) for pick, some in zip(picks, lists) for task in some]
        jobs = [
            single(
                "calls",
                [{"role": "user", "content": task}],
                everyday(pick),
                effort_for(rng.random()),
                rng.random() < args.greedy_ratio,
                600,
            )
            for pick, task in tasks[: args.calls]
        ]
        await gathered("calls", jobs)


asyncio.run(main())

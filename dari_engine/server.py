"""Loopback HTTP transports for the selected Dari model."""

import fcntl
import json
import os
import socketserver
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from types import GeneratorType
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from dari_engine.protocol import InvalidGeneration, prepare

# Requests carry images as base64; a few full-resolution screenshots fit.
LARGEST_REQUEST = 64_000_000


class ChatHandler(BaseHTTPRequestHandler):
    def reply(self, status, body):
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write(json.dumps(body).encode())

    def do_HEAD(self):
        self.send_response(200 if self.path == "/" else 404)
        self.end_headers()

    def do_GET(self):
        if self.path != "/v1/models":
            return self.send_error(404)
        server = self.server
        entry = {
            "id": server.model_name,
            "object": "model",
            "owned_by": server.model.repository.split("/", 1)[0],
            "context_window": server.context_window,
            "status": "failed"
            if server.load_error
            else "ready"
            if server.loaded.is_set()
            else "loading",
        }
        if server.load_error:
            entry["error"] = server.load_error
        self.reply(200, {"object": "list", "data": [entry]})

    def do_POST(self):
        if self.path not in ("/v1/chat/completions", "/v1/completions"):
            return self.send_error(404)
        if self.headers.get_content_type() != "application/json":
            return self.send_error(415, "Expected application/json")
        if self.headers.get("Origin") or self.headers.get("Host", "").split(":")[
            0
        ] not in ("localhost", "127.0.0.1"):
            return self.send_error(403, "Local chat clients only")
        self.server.loaded.wait()
        if self.server.load_error:
            # Drain the body first: closing on unread data resets the connection
            # and the client would never see why.
            self.rfile.read(min(int(self.headers.get("Content-Length", 0)), LARGEST_REQUEST))
            error = self.server.load_error
            return self.reply(
                503,
                {"error": {"message": error, "type": "server_error"}},
            )
        # One model serves every session: requests take turns, while
        # /v1/models still answers a session that is starting.
        with self.server.busy:
            self.answer()

    def answer(self):
        name = self.server.model_name
        runtime = self.server.runtime
        # /v1/completions continues text already rendered with the chat
        # template, so every engine can be given the same tokens to compare.
        raw = self.path == "/v1/completions"
        try:
            size = int(self.headers.get("Content-Length", 0))
            if not 0 < size <= LARGEST_REQUEST:
                raise ValueError("Invalid request size")
            request = json.loads(self.rfile.read(size))
            if request["model"] != name:
                raise ValueError(f"Expected model {name}")
            if raw:
                if not isinstance(request["prompt"], str):
                    raise TypeError("Expected prompt string")
                tools = []
            else:
                messages, tools = prepare(request)
            stream_options = request.get("stream_options") or {}
            if not isinstance(stream_options, dict):
                raise TypeError("Expected stream_options object")
            limit = int(
                request.get("max_completion_tokens", request.get("max_tokens", 512))
            )
            temperature = float(request.get("temperature", runtime.temperature))
            ids = (
                runtime.encode_raw(request["prompt"])
                if raw
                else runtime.prompt(messages, tools, request.get("reasoning_effort"))
            )
            if limit < 1 or not 0 <= temperature <= 2:
                raise ValueError(
                    "Expected positive output token budget and temperature between 0 and 2"
                )
            # A client sizes its budget from its own token estimate, which can
            # run low; the output gets the room the prompt leaves.
            if not ids:
                raise ValueError("Expected a prompt with at least one token")
            room = runtime.context_window - len(ids)
            if room < 1:
                raise ValueError(
                    f"{len(ids)} prompt tokens do not fit the "
                    f"{runtime.context_window:,}-token context window"
                )
            limit = min(limit, room)
        except (TypeError, ValueError, KeyError) as error:
            return self.reply(
                400,
                {"error": {"message": str(error), "type": "invalid_request_error"}},
            )

        meta = {
            "id": ("cmpl-" if raw else "chatcmpl-") + uuid.uuid4().hex,
            "model": name,
            "created": int(time.time()),
        }
        output = runtime.events(
            ids,
            limit,
            temperature,
            {t["function"]["name"] for t in tools},
        )

        def text(delta):
            # A raw continuation is all the text the model wrote, thinking too.
            return delta.get("reasoning_content", "") + delta.get("content", "")

        def usage(count):
            return {
                "prompt_tokens": len(ids),
                "prompt_tokens_details": {"cached_tokens": runtime.cached_tokens},
                "completion_tokens": count,
                "total_tokens": len(ids) + count,
            }

        if not request.get("stream"):
            parts, thinking, calls, written = [], [], [], []
            try:
                for delta, reason, count in output:
                    written.append(text(delta))
                    if "content" in delta:
                        parts.append(delta["content"])
                    if "reasoning_content" in delta:
                        thinking.append(delta["reasoning_content"])
                    for call in delta.get("tool_calls", []):
                        calls.append({k: v for k, v in call.items() if k != "index"})
            except InvalidGeneration as error:
                return self.reply(
                    502,
                    {"error": {"message": str(error), "type": "invalid_model_output"}},
                )
            message = {
                "role": "assistant",
                "content": "".join(parts) if parts or not calls else None,
            }
            if thinking:
                message["reasoning_content"] = "".join(thinking)
            if calls:
                message["tool_calls"] = calls
            choice = (
                {"index": 0, "text": "".join(written), "finish_reason": reason}
                if raw
                else {"index": 0, "message": message, "finish_reason": reason}
            )
            self.reply(
                200,
                dict(
                    **meta,
                    object="text_completion" if raw else "chat.completion",
                    choices=[choice],
                    usage=usage(count),
                ),
            )
            return
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.end_headers()

        def emit(delta, finish=None):
            choice = (
                {"index": 0, "text": text(delta)}
                if raw
                else {"index": 0, "delta": delta}
            )
            chunk = dict(
                **meta,
                object="text_completion" if raw else "chat.completion.chunk",
                choices=[{**choice, "finish_reason": finish}],
            )
            self.wfile.write(("data: " + json.dumps(chunk) + "\n\n").encode())

        try:
            if not raw:
                emit({"role": "assistant"})
            for delta, reason, count in output:
                if delta:
                    emit(delta)
                if reason:
                    emit({}, reason)
            if stream_options.get("include_usage"):
                chunk = dict(
                    **meta,
                    object="text_completion" if raw else "chat.completion.chunk",
                    choices=[],
                    usage=usage(count),
                )
                self.wfile.write(("data: " + json.dumps(chunk) + "\n\n").encode())
            self.wfile.write(b"data: [DONE]\n\n")
        except InvalidGeneration as error:
            body = json.dumps(
                {"error": {"message": str(error), "type": "invalid_model_output"}}
            )
            self.wfile.write(f"data: {body}\n\ndata: [DONE]\n\n".encode())
        except (BrokenPipeError, ConnectionResetError):
            pass  # The last completed prefix remains reusable.


class Server(ThreadingHTTPServer):
    daemon_threads = True
    served = False  # Whether a request was handled since the last poll.

    def server_bind(self):
        # HTTPServer's own looks up the host's full name, a reverse DNS query
        # that takes seconds on some Macs and nothing here reads.
        socketserver.TCPServer.server_bind(self)
        self.server_name, self.server_port = self.server_address[:2]

    def process_request(self, request, client_address):
        super().process_request(request, client_address)
        self.served = True

    def service_actions(self):
        # serve_forever calls this after every request and every half second
        # without one: only then is the engine resting.
        if not self.served and self.runtime is not None and not self.busy.locked():
            self.runtime.rest()
        self.served = False


class EngineThread:
    """Runs a runtime's calls on the one thread that loaded it.

    MLX streams belong to the thread that made them, so loading, generation
    and rest all happen on this thread while HTTP answers on its own."""

    def __init__(self):
        self.thread = ThreadPoolExecutor(1, thread_name_prefix="engine")
        self.runtime = None

    def call(self, function, *args):
        return self.thread.submit(function, *args).result()

    def steps(self, generator):
        try:
            while True:
                try:
                    yield self.call(next, generator)
                except StopIteration:
                    return
        finally:
            # A client that stops early closes the generator, and the runtime
            # settles its cache on close: that is MLX work too.
            self.call(generator.close)

    def __getattr__(self, name):
        value = getattr(self.runtime, name)
        if not callable(value):
            return value

        def run(*args):
            result = self.call(value, *args)
            return self.steps(result) if isinstance(result, GeneratorType) else result

        return run


def serve(name, model, snapshot, port, context_window, weights="official"):
    with Server(("127.0.0.1", port), ChatHandler) as server:
        server.model_name = name
        server.model = model
        server.context_window = context_window
        server.runtime = None
        server.load_error = None
        server.loaded = threading.Event()
        server.busy = threading.Lock()
        engine = EngineThread()

        # Answer while the weights load, so a coding agent can open at once:
        # /v1/models reports progress and chat requests wait for the model.
        def load():
            try:
                engine.runtime = model.backend.load(snapshot, context_window, weights)
                server.runtime = engine
                print(
                    f"{name} ready on port {server.server_port}; context: {context_window:,} tokens; weights: {snapshot}",
                    flush=True,
                )
            # The runtime rejects a bad window with SystemExit; report it too.
            except (Exception, SystemExit) as error:
                server.load_error = f"{name} failed to load: {error}"
                print(server.load_error, flush=True)
            finally:
                server.loaded.set()

        engine.thread.submit(load)
        if sessions := os.environ.get("DARI_ENGINE_SESSIONS"):
            # Coding sessions that started this engine each hold the file
            # shared; once the last one exits, so does the engine, at once,
            # even mid-load. The port, the weights and this lock go together,
            # so a new session waits for all three and starts a fresh engine.
            held = open(sessions, "a")

            def watch():
                fcntl.flock(held, fcntl.LOCK_EX)
                print(f"{name} stopping: no session is using it", flush=True)
                os._exit(0)

            threading.Thread(target=watch, daemon=True).start()
        print(f"{name} loading on port {server.server_port}", flush=True)
        if port_file := os.environ.get("DARI_SESSION_PORT_FILE"):
            with open(port_file, "w", encoding="ascii") as listening:
                listening.write(str(server.server_port))
        server.serve_forever()

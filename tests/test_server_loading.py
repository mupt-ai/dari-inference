"""A coding agent opens while the engine loads, so the engine answers at once."""

import fcntl
import json
import os
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from types import SimpleNamespace

from dari_engine import server


class Backend:
    FAMILY = "fake"
    WEIGHT_FORMAT = "fake"

    def __init__(self, error=None, prompt_tokens=None):
        self.prompt_tokens = prompt_tokens  # None: the prompt is refused.
        self.release = threading.Event()
        self.prompted = threading.Event()  # A chat request reached the model.
        self.answer = threading.Event()  # ...and may finish.
        self.error = error

    def load(self, snapshot, context_window, weights):
        self.release.wait()
        if self.error:
            raise RuntimeError(self.error)
        return SimpleNamespace(
            context_window=context_window,
            temperature=1.0,
            cached_tokens=0,
            rest=lambda: None,
            prompt=self.prompt,
            encode_raw=lambda text: [0] * len(text),
            # Writes until its budget runs out.
            events=lambda ids, limit, temperature, tools: iter(
                [({"reasoning_content": "hm "}, None, 1), ({"content": "ok"}, "length", limit)]
            ),
        )

    def prompt(self, messages, tools, effort=None):
        self.prompted.set()
        self.answer.wait()
        if self.prompt_tokens is None:
            raise ValueError("done")
        return [0] * self.prompt_tokens


def start(backend):
    port_file = os.path.join(tempfile.mkdtemp(), "port")
    os.environ["DARI_SESSION_PORT_FILE"] = port_file
    model = SimpleNamespace(repository="org/model", backend=backend)
    threading.Thread(
        target=server.serve, args=("m", model, None, 0, 4096), daemon=True
    ).start()
    for _ in range(400):
        if port := published(port_file):
            return f"http://127.0.0.1:{port}"
        time.sleep(0.05)
    raise AssertionError("engine never published its port")


def published(port_file):
    if os.path.exists(port_file):
        with open(port_file) as file:
            return file.read()
    return ""


def chat(base, messages=({"role": "user", "content": "hi"},), **fields):
    request = urllib.request.Request(
        base + "/v1/chat/completions",
        data=json.dumps({"model": "m", "messages": messages, **fields}).encode(),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=5) as response:
            return response.status, json.load(response)
    except urllib.error.HTTPError as error:
        return error.code, json.load(error)


def complete(base, prompt, **fields):
    request = urllib.request.Request(
        base + "/v1/completions",
        data=json.dumps({"model": "m", "prompt": prompt, **fields}).encode(),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=5) as response:
            return response.status, response.read().decode()
    except urllib.error.HTTPError as error:
        return error.code, error.read().decode()


def models(base):
    with urllib.request.urlopen(base + "/v1/models", timeout=2) as response:
        return json.load(response)["data"][0]


class Loading(unittest.TestCase):
    def test_reports_loading_and_holds_requests_until_ready(self):
        backend = Backend(prompt_tokens=10)
        backend.answer.set()
        base = start(backend)
        entry = models(base)
        self.assertEqual((entry["status"], entry["context_window"]), ("loading", 4096))

        result = []
        waiting = threading.Thread(target=lambda: result.append(chat(base)))
        waiting.start()
        time.sleep(0.3)
        self.assertEqual(result, [], "a request during load must wait, not fail")
        backend.release.set()
        waiting.join(5)
        self.assertEqual(result[0][0], 200)
        self.assertEqual(models(base)["status"], "ready")

    def test_a_failed_load_is_reported_and_refuses_requests(self):
        backend = Backend(error="out of memory")
        base = start(backend)
        backend.release.set()
        time.sleep(0.2)
        entry = models(base)
        self.assertEqual(entry["status"], "failed")
        self.assertIn("out of memory", entry["error"])
        status, body = chat(base)
        self.assertEqual(status, 503)
        self.assertIn("out of memory", body["error"]["message"])


class Budget(unittest.TestCase):
    def serve(self, prompt_tokens):
        backend = Backend(prompt_tokens=prompt_tokens)
        backend.release.set()
        backend.answer.set()
        return start(backend)

    def test_output_gets_the_room_the_prompt_leaves(self):
        # A client that undercounts its prompt asks for more than fits.
        status, body = chat(self.serve(4000), max_tokens=500)
        self.assertEqual(status, 200)
        self.assertEqual(body["usage"]["completion_tokens"], 96)

    def test_a_budget_that_fits_is_kept(self):
        status, body = chat(self.serve(1000), max_tokens=500)
        self.assertEqual(body["usage"]["completion_tokens"], 500)

    def test_a_raw_completion_continues_the_text_it_is_given(self):
        base = self.serve(None)
        status, body = complete(base, "x" * 4000, max_tokens=500)
        body = json.loads(body)
        self.assertEqual((status, body["object"]), (200, "text_completion"))
        self.assertEqual(body["choices"][0]["text"], "hm ok")
        self.assertEqual(body["usage"]["completion_tokens"], 96)

    def test_a_raw_completion_streams_text_and_usage(self):
        base = self.serve(None)
        status, body = complete(
            base, "hi", stream=True, stream_options={"include_usage": True}
        )
        chunks = [
            json.loads(line[6:]) for line in body.splitlines()
            if line.startswith("data: ") and line != "data: [DONE]"
        ]
        self.assertEqual(status, 200)
        self.assertEqual("".join(c["choices"][0]["text"] for c in chunks if c["choices"]), "hm ok")
        self.assertEqual(chunks[-1]["usage"]["prompt_tokens"], 2)

    def test_an_empty_raw_prompt_is_refused(self):
        status, body = complete(self.serve(None), "")
        self.assertEqual(status, 400)
        self.assertIn("at least one token", body)

    def test_a_prompt_that_fills_the_window_is_refused(self):
        status, body = chat(self.serve(4096), max_tokens=500)
        self.assertEqual(status, 400)
        self.assertIn("4096 prompt tokens do not fit", body["error"]["message"])



class Sharing(unittest.TestCase):
    def test_a_starting_session_is_answered_while_another_generates(self):
        backend = Backend()
        backend.release.set()
        base = start(backend)
        busy = threading.Thread(target=chat, args=(base,))
        busy.start()
        self.assertTrue(backend.prompted.wait(5))
        self.assertEqual(models(base)["status"], "ready")
        backend.answer.set()
        busy.join(5)

    def test_stops_once_no_session_holds_it_even_while_loading(self):
        folder = tempfile.mkdtemp()
        sessions, port_file = (os.path.join(folder, n) for n in ("sessions.lock", "port"))
        first, second = open(sessions, "a"), open(sessions, "a")
        fcntl.flock(first, fcntl.LOCK_SH)
        fcntl.flock(second, fcntl.LOCK_SH)
        inference = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        # Its weights never finish loading.
        engine = subprocess.Popen(
            [sys.executable, "-P", "-c", "from tests.test_server_loading import *; "
             "server.serve('m', SimpleNamespace(repository='o/m', backend=Backend()), None, 0, 4096)"],
            env={**os.environ, "PYTHONPATH": inference, "DARI_ENGINE_SESSIONS": sessions,
                 "DARI_SESSION_PORT_FILE": port_file},
            stdout=subprocess.DEVNULL,
        )
        self.addCleanup(engine.kill)
        for _ in range(400):
            if published(port_file):
                break
            time.sleep(0.05)
        else:
            self.fail("engine never published its port")
        first.close()
        time.sleep(0.5)
        self.assertIsNone(engine.poll(), "stopped while a session still uses it")
        second.close()
        self.assertEqual(engine.wait(20), 0, "outlived its last session")


if __name__ == "__main__":
    unittest.main()

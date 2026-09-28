from http.server import ThreadingHTTPServer
import json
import os
import threading
import unittest
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from policy_http import PolicyHandler


class Runtime:
    def health(self):
        return {"kind": "grpo_policy_health"}


class PolicyHttpTest(unittest.TestCase):
    def setUp(self) -> None:
        PolicyHandler.runtime = Runtime()
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), PolicyHandler)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.addCleanup(self.server.shutdown)

    def post(self, headers: dict[str, str]) -> dict:
        request = Request(
            f"http://127.0.0.1:{self.server.server_port}/health",
            data=b"{}",
            headers={"content-type": "application/json", **headers},
        )
        with urlopen(request) as response:
            return json.loads(response.read())

    def test_bearer_token_is_required_only_when_configured(self) -> None:
        with patch.dict(os.environ, {"GRPO_POLICY_TOKEN": ""}):
            self.assertEqual(self.post({})["kind"], "grpo_policy_health")
        with patch.dict(os.environ, {"GRPO_POLICY_TOKEN": "secret"}):
            with self.assertRaises(HTTPError) as raised:
                self.post({"authorization": "Bearer wrong"})
            self.assertEqual(raised.exception.code, 401)
            self.assertEqual(
                self.post({"authorization": "Bearer secret"})["kind"],
                "grpo_policy_health",
            )


if __name__ == "__main__":
    unittest.main()

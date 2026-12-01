"""Tests for the model client's token count and its context-overflow error.

The server is the in-process ``FakeOpenAI`` (or a closed port, for "server
down").

Run with::

    cd qwen-local/mcp && python3 -m unittest discover -s tests -p 'test_*.py'
"""

import json
import socket
import unittest
from unittest import mock

import client
import fake_openai
from fake_openai import FakeOpenAI


def _closed_port():
    """Bind then release a port, returning a number nothing is listening on."""
    s = socket.socket()
    try:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]
    finally:
        s.close()


def _messages(content):
    return [{"role": "user", "content": content}]


def mock_reply(status, body):
    """Make every POST to the fake answer ``status`` with ``body`` (JSON, or a raw string)."""
    raw = body.encode("utf-8") if isinstance(body, str) else json.dumps(body).encode("utf-8")

    def do_post(handler):
        handler.rfile.read(int(handler.headers.get("Content-Length") or 0))
        handler.send_response(status)
        handler.send_header("Content-Type", "application/json")
        handler.send_header("Content-Length", str(len(raw)))
        handler.end_headers()
        handler.wfile.write(raw)

    return mock.patch.object(fake_openai._Handler, "do_POST", do_post)


class TokenizeTest(unittest.TestCase):
    def test_tokenize_counts_and_unsupported(self):
        with FakeOpenAI(tokens_per_char=1.0) as fake:
            self.assertEqual(client.tokenize("abcd", base_url=fake.base_url), 4)
        self.assertEqual(fake.tokenize_requests, [{"content": "abcd"}])
        with FakeOpenAI() as fake:  # no /tokenize endpoint: 404
            self.assertIsNone(client.tokenize("abcd", base_url=fake.base_url))
        closed = "http://127.0.0.1:{}".format(_closed_port())
        with self.assertRaises(client.QwenConnectionError):
            client.tokenize("abcd", base_url=closed)

    def test_tokenize_body_without_tokens_is_unsupported(self):
        with FakeOpenAI() as fake:
            for status, body in ((405, {"error": "method"}), (200, {"count": 4}),
                                 (200, {"tokens": "abcd"})):
                with self.subTest(status=status, body=body):
                    with mock_reply(status, body):
                        self.assertIsNone(client.tokenize("abcd", base_url=fake.base_url))

    def test_tokenize_server_error_raises_connection_error(self):
        with FakeOpenAI() as fake:
            with mock_reply(500, {"error": {"message": "boom"}}):
                with self.assertRaises(client.QwenConnectionError):
                    client.tokenize("abcd", base_url=fake.base_url)


class ContextExceededTest(unittest.TestCase):
    def test_chat_context_exceeded_raises_specific_error(self):
        self.assertFalse(issubclass(client.QwenContextExceeded, client.QwenConnectionError))
        with FakeOpenAI(context_limit=10) as fake:
            with self.assertRaises(client.QwenContextExceeded):
                client.chat(_messages("x" * 1000), base_url=fake.base_url, model="m", timeout=5)
            # A request that fits goes through.
            reply = client.chat(_messages("hi"), base_url=fake.base_url, model="m", timeout=5)
        self.assertEqual(reply["finish_reason"], "stop")

    def test_context_exceeded_by_message(self):
        # Servers that do not set the error type still say so in the message.
        body = {"error": {"code": 400, "type": "invalid_request_error",
                          "message": "the request exceeds the available context size, try "
                                     "increasing it"}}
        with FakeOpenAI() as fake:
            with mock_reply(400, body):
                with self.assertRaises(client.QwenContextExceeded):
                    client.chat(_messages("x"), base_url=fake.base_url, model="m", timeout=5)

    def test_other_http_400_is_connection_error(self):
        body = {"error": {"code": 400, "type": "invalid_request_error", "message": "bad JSON"}}
        with FakeOpenAI() as fake:
            for status, reply in ((400, body), (400, "not json"), (500, body)):
                with self.subTest(status=status, reply=reply):
                    with mock_reply(status, reply):
                        with self.assertRaises(client.QwenConnectionError):
                            client.chat(_messages("x"), base_url=fake.base_url, model="m",
                                        timeout=5)


if __name__ == "__main__":
    unittest.main()

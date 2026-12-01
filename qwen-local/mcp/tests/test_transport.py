"""Tests for the stdio transport: concurrent ``tools/call`` and cancellation.

``server.serve`` is driven through an ``os.pipe()`` standing in for stdin and a
thread-safe in-memory stdout; throwaway tools are registered for each test.
``client.chat`` (cancellation, ``finish_reason``, malformed URLs) is checked
against the in-process fake server.

Run with::

    cd qwen-local/mcp && python3 -m unittest discover -s tests -p 'test_*.py'
"""

import json
import os
import threading
import time
import unittest
from unittest import mock

import client
import server
from fake_openai import FakeOpenAI

EMPTY_SCHEMA = {"type": "object", "properties": {}, "additionalProperties": False}


def _call(req_id, name):
    return {
        "jsonrpc": "2.0",
        "id": req_id,
        "method": "tools/call",
        "params": {"name": name, "arguments": {}},
    }


class _Stdout:
    """Thread-safe in-memory stdout that records the JSON-RPC responses written."""

    def __init__(self):
        self._cond = threading.Condition()
        self._pending = ""
        self.responses = []

    def write(self, text):
        with self._cond:
            self._pending += text
            *lines, self._pending = self._pending.split("\n")
            self.responses.extend(json.loads(line) for line in lines if line)
            self._cond.notify_all()

    def flush(self):
        pass

    def ids(self):
        with self._cond:
            return [r.get("id") for r in self.responses]

    def wait_for(self, req_id, timeout):
        """Wait until a response with ``req_id`` is written; True if it was."""
        with self._cond:
            return self._cond.wait_for(
                lambda: any(r.get("id") == req_id for r in self.responses), timeout
            )


class ServeTest(unittest.TestCase):
    def setUp(self):
        self.slow_started = threading.Event()
        self.saw_cancel = threading.Event()
        self.release = threading.Event()
        server.register("slow", EMPTY_SCHEMA, self._slow, cancellable=True)
        self.addCleanup(server.TOOLS.pop, "slow", None)
        server.register("fast", EMPTY_SCHEMA, lambda: "fast")
        self.addCleanup(server.TOOLS.pop, "fast", None)

        read_fd, self._write_fd = os.pipe()
        self.stdin = os.fdopen(read_fd, "r", encoding="utf-8")
        self.out = _Stdout()
        self.serving = threading.Thread(
            target=server.serve, args=(self.stdin, self.out), daemon=True
        )
        self.serving.start()

    def tearDown(self):
        self.release.set()
        self._close_stdin()
        self.serving.join(5.0)
        self.stdin.close()

    def _slow(self, cancel):
        """Cancellable throwaway tool: block until cancelled or released (≤ 5 s)."""
        self.slow_started.set()
        deadline = time.monotonic() + 5.0
        while time.monotonic() < deadline and not self.release.is_set():
            if cancel.wait(0.01):
                self.saw_cancel.set()
                return "cancelled"
        return "released"

    def _send(self, message):
        os.write(self._write_fd, (json.dumps(message) + "\n").encode("utf-8"))

    def _close_stdin(self):
        if self._write_fd is not None:
            os.close(self._write_fd)
            self._write_fd = None

    def test_tools_call_runs_concurrently(self):
        self._send(_call(1, "slow"))
        self.assertTrue(self.slow_started.wait(2.0))
        self._send(_call(2, "fast"))
        self.assertTrue(self.out.wait_for(2, 2.0), "fast call blocked behind slow call")
        self.release.set()
        self.assertTrue(self.out.wait_for(1, 2.0))
        order = self.out.ids()
        self.assertLess(order.index(2), order.index(1))  # 2 answered first

    def test_cancel_sets_event_and_suppresses_response(self):
        self._send(_call(1, "slow"))
        self.assertTrue(self.slow_started.wait(2.0))
        self._send({
            "jsonrpc": "2.0",
            "method": "notifications/cancelled",
            "params": {"requestId": 1, "reason": "user interrupted"},
        })
        self.assertTrue(self.saw_cancel.wait(1.0))
        self._close_stdin()
        self.serving.join(2.0)
        self.assertFalse(self.serving.is_alive())
        self.assertNotIn(1, self.out.ids())

    def test_eof_cancels_inflight(self):
        self._send(_call(1, "slow"))
        self.assertTrue(self.slow_started.wait(2.0))
        self._close_stdin()
        self.serving.join(2.0)
        self.assertFalse(self.serving.is_alive(), "serve() did not return after EOF")
        self.assertTrue(self.saw_cancel.is_set())

    def test_error_escaping_dispatch_answers_internal_error(self):
        server.register("unencodable", EMPTY_SCHEMA, lambda: {"value": object()})
        self.addCleanup(server.TOOLS.pop, "unencodable", None)
        bad_calls = {
            1: "not an object",
            2: {"name": ["x"], "arguments": {}},
            3: {"name": "unencodable", "arguments": {}},
        }
        for req_id, params in bad_calls.items():
            self._send({"jsonrpc": "2.0", "id": req_id, "method": "tools/call", "params": params})
        for req_id in bad_calls:
            with self.subTest(req_id=req_id):
                self.assertTrue(self.out.wait_for(req_id, 2.0), "no response: client would hang")
                response = next(r for r in self.out.responses if r.get("id") == req_id)
                self.assertEqual(response["error"]["code"], -32603)


    def response(self, req_id):
        return next(r for r in self.out.responses if r.get("id") == req_id)

    def test_non_object_params_inline_keeps_serving(self):
        self._send({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": "x"})
        self._send({"jsonrpc": "2.0", "id": 2, "method": "ping"})
        self.assertTrue(self.out.wait_for(2, 2.0), "the server stopped answering")
        self.assertEqual(self.response(1)["result"]["protocolVersion"], server.PROTOCOL_VERSION)
        self.assertEqual(self.response(2)["result"], {})
        self.assertTrue(self.serving.is_alive())

    def test_error_in_inline_dispatch_answers_internal_error(self):
        real_dispatch = server.dispatch

        def dispatch(request, cancel=None):
            if request.get("method") == "boom":
                raise RuntimeError("boom")
            return real_dispatch(request, cancel=cancel)

        with mock.patch.object(server, "dispatch", side_effect=dispatch):
            self._send({"jsonrpc": "2.0", "id": 1, "method": "boom"})
            self._send({"jsonrpc": "2.0", "method": "boom"})  # a notification: no answer
            self._send({"jsonrpc": "2.0", "id": 2, "method": "ping"})
            self.assertTrue(self.out.wait_for(2, 2.0), "the server stopped answering")
        self.assertEqual(self.response(1)["error"]["code"], -32603)
        self.assertIn("boom", self.response(1)["error"]["message"])
        self.assertEqual(self.out.ids(), [1, 2])


class ChatTest(unittest.TestCase):
    def test_chat_cancel_aborts_inflight_request(self):
        release = threading.Event()

        def slow_reply(request):
            release.wait(10.0)  # a model that takes 10 s, cut short at cleanup
            return {"choices": [{"message": {"content": "late"}, "finish_reason": "stop"}]}

        cancel = threading.Event()
        timer = threading.Timer(0.2, cancel.set)
        with FakeOpenAI(chat_response=slow_reply) as fake:
            try:
                start = time.monotonic()
                timer.start()
                with self.assertRaises(client.QwenCancelled):
                    client.chat(
                        [{"role": "user", "content": "hi"}],
                        base_url=fake.base_url,
                        model="qwen3.6",
                        timeout=30,
                        cancel=cancel,
                    )
                elapsed = time.monotonic() - start
            finally:
                timer.cancel()
                timer.join()
                release.set()
        self.assertLess(elapsed, 2.0)

    def test_chat_returns_finish_reason(self):
        with FakeOpenAI() as fake:
            reply = client.chat(
                [{"role": "user", "content": "hi"}],
                base_url=fake.base_url,
                model="qwen3.6",
                timeout=5,
                cancel=threading.Event(),
            )
        self.assertEqual(set(reply), {"message", "timings", "finish_reason"})
        self.assertEqual(reply["finish_reason"], "stop")

    def test_chat_bad_url_raises_connection_error(self):
        for base_url in ("http://127.0.0.1:notaport", "127.0.0.1:8080"):
            with self.subTest(base_url=base_url):
                with self.assertRaises(client.QwenConnectionError):
                    client.chat(
                        [{"role": "user", "content": "hi"}],
                        base_url=base_url,
                        model="qwen3.6",
                        timeout=5,
                    )


if __name__ == "__main__":
    unittest.main()

"""Tests for the digest engine: line numbering, parts and the model calls.

The model is the in-process ``FakeOpenAI``; part budgets are kept tiny so no
test sends a realistic, multi-thousand-token payload.

Run with::

    cd qwen-local/mcp && python3 -m unittest discover -s tests -p 'test_*.py'
"""

import http.client
import json
import socket
import threading
import unittest
from unittest import mock

import client
import config
import digest
import files
from fake_openai import FakeOpenAI


def _cfg(base_url, max_parts=8):
    return config.Config(
        base_url=base_url,
        model="qwen3.6",
        runs_dir="unused",
        raw_max=7000,
        cmd_timeout=600,
        max_parts=max_parts,
    )


def _reply(content, finish_reason="stop"):
    return {
        "choices": [
            {
                "index": 0,
                "message": {"role": "assistant", "content": content},
                "finish_reason": finish_reason,
            }
        ],
        "timings": {},
    }


def _closed_port():
    """Bind then release a port, returning a number nothing is listening on."""
    s = socket.socket()
    try:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]
    finally:
        s.close()


def _user(request):
    """The user message of a recorded ``(path, body)`` request."""
    return request[1]["messages"][-1]["content"]


def _lines(first, last):
    return "".join("line {}\n".format(i) for i in range(first, last + 1))


# Numbered, this text needs exactly two parts of TWO_PART_BUDGET tokens.
TWO_PART_TEXT = _lines(1, 15)
TWO_PART_BUDGET = 30


class NumberLinesTest(unittest.TestCase):
    def test_number_lines(self):
        self.assertEqual(digest.number_lines("a\nb"), "L1: a\nL2: b")
        self.assertEqual(digest.number_lines("a", start=10), "L10: a")

    def test_number_lines_keeps_trailing_newline(self):
        self.assertEqual(digest.number_lines("a\nb\n"), "L1: a\nL2: b\n")
        self.assertEqual(digest.number_lines("a\n\nb"), "L1: a\nL2: \nL3: b")
        self.assertEqual(digest.number_lines(""), "")


class SplitPartsTest(unittest.TestCase):
    def _check_parts(self, text, parts, budget):
        """Parts rebuild ``text``, fit ``budget`` and carry their first line's number."""
        self.assertEqual("".join(chunk for _, chunk in parts), text)
        offset = 0
        for first, chunk in parts:
            self.assertLessEqual(files.estimate_tokens(chunk), budget)
            self.assertEqual(first, text.count("\n", 0, offset) + 1)
            offset += len(chunk)

    def test_split_parts_respects_budget_and_round_trips(self):
        text = "".join("{} {}\n".format(i, "x" * (i % 17)) for i in range(1, 201))
        parts = digest.split_parts(text, 20)
        self.assertGreater(len(parts), 1)
        self._check_parts(text, parts, 20)
        for first, chunk in parts:
            self.assertTrue(chunk.startswith("{} ".format(first)), chunk)

    def test_split_parts_single_part_when_it_fits(self):
        self.assertEqual(digest.split_parts("a\nb\n", 100), [(1, "a\nb\n")])
        self.assertEqual(digest.split_parts("", 100), [])

    def test_split_parts_single_huge_line(self):
        budget = 10
        huge = "x" * 350  # ten times the 35-character (10-token) budget
        text = "head\n" + huge + "\ntail\n"
        parts = digest.split_parts(text, budget)
        self.assertGreater(len(parts), 2)
        self._check_parts(text, parts, budget)
        self.assertEqual(parts[0], (1, "head\n"))
        self.assertTrue(parts[-1][1].endswith("tail\n"))

    def test_split_parts_prefers_blank_line(self):
        text = "p1 line one\n\np2 line two\np2 line three\n"
        plain = digest.split_parts(text, 10)
        self.assertEqual(plain[0], (1, "p1 line one\n\np2 line two\n"))
        parts = digest.split_parts(text, 10, prefer_blank=True)
        self.assertEqual(parts, [(1, "p1 line one\n\n"), (3, "p2 line two\np2 line three\n")])
        self._check_parts(text, parts, 10)

    def test_split_parts_ignores_blank_line_in_first_half(self):
        text = "\n" + "a" * 10 + "\n" + "b" * 10 + "\n" + "c" * 20 + "\n"
        parts = digest.split_parts(text, 10, prefer_blank=True)
        self.assertEqual(parts[0], (1, "\n" + "a" * 10 + "\n" + "b" * 10 + "\n"))
        self._check_parts(text, parts, 10)


class ConsolidateTest(unittest.TestCase):
    def test_constants(self):
        self.assertEqual(digest.CONSOLIDATE_PART_TOKENS, 80_000)
        self.assertEqual(digest.TRANSFORM_PART_TOKENS, 40_000)
        self.assertEqual(digest.CHAT_TIMEOUT, 3600)

    def test_consolidate_single_part(self):
        with FakeOpenAI(chat_response=_reply("the answer")) as fake:
            result = digest.consolidate("alpha\nbeta\n", "find beta", cfg=_cfg(fake.base_url))
        self.assertEqual(result, {"text": "the answer", "parts": 1, "warnings": []})
        self.assertEqual(len(fake.requests), 1)
        body = fake.requests[0][1]
        self.assertEqual(body["messages"][0]["role"], "system")
        self.assertIn("L123: ", body["messages"][0]["content"])
        user = _user(fake.requests[0])
        self.assertIn("L1: alpha", user)
        self.assertIn("L2: beta", user)
        self.assertIn("find beta", user)
        self.assertEqual(body["max_tokens"], 4096)
        self.assertFalse(body["chat_template_kwargs"]["enable_thinking"])

    def test_consolidate_long_output_raises_max_tokens(self):
        with FakeOpenAI(chat_response=_reply("long")) as fake:
            digest.consolidate("a\n", "summarize", cfg=_cfg(fake.base_url), long_output=True)
        self.assertEqual(fake.requests[0][1]["max_tokens"], 16384)

    def test_long_output_limit_only_on_final_request(self):
        with FakeOpenAI(chat_response=_reply("ok")) as fake:
            result = digest.consolidate(
                TWO_PART_TEXT,
                "summarize",
                cfg=_cfg(fake.base_url),
                long_output=True,
                part_tokens=TWO_PART_BUDGET,
            )
        self.assertEqual(result["parts"], 2)
        limits = [body["max_tokens"] for _, body in fake.requests]
        self.assertEqual(limits, [4096, 4096, 16384])  # two parts, then the reduce
        systems = [body["messages"][0]["content"] for _, body in fake.requests]
        for system in systems[:2]:  # the parts: concise prompt
            self.assertIn(digest.BRIEF_RULE, system)
            self.assertNotIn(digest.LONG_RULE, system)
        self.assertIn(digest.LONG_RULE, systems[2])  # the reduce: long prompt
        self.assertNotIn(digest.BRIEF_RULE, systems[2])

    def test_long_output_single_part_uses_long_prompt(self):
        with FakeOpenAI(chat_response=_reply("ok")) as fake:
            digest.consolidate("a\n", "summarize", cfg=_cfg(fake.base_url), long_output=True)
        system = fake.requests[0][1]["messages"][0]["content"]
        self.assertIn(digest.LONG_RULE, system)
        self.assertNotIn(digest.BRIEF_RULE, system)

    def test_consolidate_multi_part_reduces(self):
        text = _lines(1, 60)
        budget = 60
        expected = len(digest.split_parts(digest.number_lines(text), budget))
        self.assertGreaterEqual(expected, 2)
        with FakeOpenAI() as fake:
            fake.set_chat_response(lambda request: _reply("[answer {}]".format(len(fake.requests))))
            result = digest.consolidate(
                text, "count lines", cfg=_cfg(fake.base_url, max_parts=100), part_tokens=budget
            )
        self.assertEqual(result["parts"], expected)
        self.assertEqual(len(fake.requests), expected + 1)
        self.assertEqual(result["text"], "[answer {}]".format(expected + 1))
        for request in fake.requests[:expected]:
            self.assertIn("count lines", _user(request))
        # Parts keep the global line numbering.
        self.assertIn("L60: line 60", _user(fake.requests[expected - 1]))
        last = _user(fake.requests[-1])
        self.assertIn("count lines", last)
        self.assertIn("lines 1-", last)
        for n in range(1, expected + 1):
            self.assertIn("[answer {}]".format(n), last)

    def test_consolidate_too_large_checked_before_any_request(self):
        numbered = digest.number_lines(TWO_PART_TEXT)
        self.assertEqual(len(digest.split_parts(numbered, TWO_PART_BUDGET)), 2)
        with FakeOpenAI() as fake:
            with self.assertRaises(digest.TooLarge) as ctx:
                digest.consolidate(
                    TWO_PART_TEXT,
                    "x",
                    cfg=_cfg(fake.base_url, max_parts=1),
                    part_tokens=TWO_PART_BUDGET,
                )
        self.assertEqual(ctx.exception.parts_needed, 2)
        self.assertEqual(ctx.exception.est_tokens, files.estimate_tokens(numbered))
        self.assertEqual(fake.requests, [])

    def test_max_parts_below_one_is_one(self):
        with FakeOpenAI(chat_response=_reply("ok")) as fake:
            cfg = _cfg(fake.base_url, max_parts=0)
            self.assertEqual(digest.consolidate("a\n", "x", cfg=cfg)["text"], "ok")
            with self.assertRaises(digest.TooLarge):
                digest.consolidate(TWO_PART_TEXT, "x", cfg=cfg, part_tokens=TWO_PART_BUDGET)
        self.assertEqual(len(fake.requests), 1)


class TransformTest(unittest.TestCase):
    def test_transform_concatenates_without_numbering(self):
        text = "para one\n\npara two\n\npara three\n"
        self.assertEqual(len(digest.split_parts(text, 4, prefer_blank=True)), 3)

        def respond(request):
            n = len(fake.requests)
            return _reply("T{}".format(n) + ("\n" if n == 2 else ""))

        with FakeOpenAI() as fake:
            fake.set_chat_response(respond)
            result = digest.transform(
                text, "translate", cfg=_cfg(fake.base_url), part_tokens=4
            )
        # Each piece keeps the line breaks that ended its source part.
        self.assertEqual(result, {"text": "T1\n\nT2\n\nT3\n", "parts": 3, "warnings": []})
        self.assertEqual(len(fake.requests), 3)
        for request in fake.requests:
            self.assertNotIn("L1: ", json.dumps(request[1]))
            self.assertIn("translate", _user(request))
        self.assertIn("para one", _user(fake.requests[0]))
        self.assertEqual(
            fake.requests[0][1]["max_tokens"],
            2 * files.estimate_tokens("para one\n\n") + 1024,
        )

    def test_transform_keeps_blank_line_at_part_start(self):
        text = "aaaa\nbbbb\n\ncccc\n"
        self.assertEqual(
            digest.split_parts(text, 3, prefer_blank=True), [(1, "aaaa\nbbbb\n"), (3, "\ncccc\n")]
        )
        with FakeOpenAI() as fake:
            fake.set_chat_response(lambda request: _reply("X{}".format(len(fake.requests))))
            result = digest.transform(text, "upper-case", cfg=_cfg(fake.base_url), part_tokens=3)
        self.assertEqual(result["text"], "X1\n\nX2\n")

    def test_transform_max_tokens_capped(self):
        text = "x" * 105_000 + "\n"  # ~30K estimated tokens: 2 * est + 1024 > 60 000
        with FakeOpenAI(chat_response=_reply("y")) as fake:
            digest.transform(text, "upper-case", cfg=_cfg(fake.base_url))
        self.assertEqual(fake.requests[0][1]["max_tokens"], 60_000)

    def test_transform_too_large_checked_before_any_request(self):
        with FakeOpenAI() as fake:
            with self.assertRaises(digest.TooLarge) as ctx:
                digest.transform(
                    TWO_PART_TEXT, "x", cfg=_cfg(fake.base_url, max_parts=1), part_tokens=20
                )
        self.assertGreaterEqual(ctx.exception.parts_needed, 2)
        self.assertEqual(fake.requests, [])


class FailureTest(unittest.TestCase):
    def test_model_error_raises_unavailable(self):
        with FakeOpenAI(chat_status=500) as fake:
            with self.assertRaises(digest.ModelUnavailable):
                digest.consolidate("a\n", "x", cfg=_cfg(fake.base_url))
            with self.assertRaises(digest.ModelUnavailable):
                digest.transform("a\n", "x", cfg=_cfg(fake.base_url))
        closed = _cfg("http://127.0.0.1:{}".format(_closed_port()))
        with self.assertRaises(digest.ModelUnavailable):
            digest.consolidate("a\n", "x", cfg=closed)
        with self.assertRaises(digest.ModelUnavailable):
            digest.transform("a\n", "x", cfg=closed)

    def test_malformed_reply_raises_unavailable(self):
        for reply in ([], {}, {"choices": [{"message": {"content": None}}]}):
            with self.subTest(reply=reply):
                with FakeOpenAI(chat_response=reply) as fake:
                    with self.assertRaises(digest.ModelUnavailable):
                        digest.consolidate("a\n", "x", cfg=_cfg(fake.base_url))
                    with self.assertRaises(digest.ModelUnavailable):
                        digest.transform("a\n", "x", cfg=_cfg(fake.base_url))

    def test_malformed_url_raises_unavailable(self):
        with self.assertRaises(digest.ModelUnavailable):
            digest.consolidate("a\n", "x", cfg=_cfg("http://[bad"))

    def test_any_chat_exception_raises_unavailable(self):
        for exc in (ValueError("bad"), AttributeError("bad"), http.client.InvalidURL("bad")):
            with self.subTest(exc=type(exc).__name__):
                with mock.patch.object(client, "chat", side_effect=exc):
                    with self.assertRaises(digest.ModelUnavailable):
                        digest.consolidate("a\n", "x", cfg=_cfg("http://unused"))
                    with self.assertRaises(digest.ModelUnavailable):
                        digest.transform("a\n", "x", cfg=_cfg("http://unused"))

    def test_failure_in_second_part_raises_unavailable(self):
        def first_ok_then_500(request):
            fake.chat_status = 500  # every later request fails
            return _reply("partial")

        for run in (digest.consolidate, digest.transform):
            with self.subTest(run=run.__name__):
                with FakeOpenAI() as fake:
                    fake.set_chat_response(first_ok_then_500)
                    with self.assertRaises(digest.ModelUnavailable):
                        run(
                            TWO_PART_TEXT,
                            "x",
                            cfg=_cfg(fake.base_url),
                            part_tokens=TWO_PART_BUDGET,
                        )
                self.assertEqual(len(fake.requests), 2)

    def test_length_finish_reason_warns(self):
        with FakeOpenAI(chat_response=_reply("cut", "length")) as fake:
            consolidated = digest.consolidate("a\n", "x", cfg=_cfg(fake.base_url))
            transformed = digest.transform("a\n", "x", cfg=_cfg(fake.base_url))
        self.assertEqual(consolidated["text"], "cut")
        self.assertTrue(consolidated["warnings"])
        self.assertTrue(transformed["warnings"])

    def test_think_flag_forwarded(self):
        with FakeOpenAI(chat_response=_reply("ok")) as fake:
            digest.consolidate("a\n", "x", cfg=_cfg(fake.base_url), think=True)
            digest.transform("a\n", "x", cfg=_cfg(fake.base_url), think=True)
        for _, body in fake.requests:
            self.assertIs(body["chat_template_kwargs"]["enable_thinking"], True)

    def test_chat_timeout_is_one_hour(self):
        with mock.patch.object(client, "chat", return_value={
            "message": {"content": "ok"}, "timings": {}, "finish_reason": "stop"
        }) as chat:
            digest.consolidate("a\n", "x", cfg=_cfg("http://unused"))
            digest.transform("a\n", "x", cfg=_cfg("http://unused"))
        for call in chat.call_args_list:
            self.assertEqual(call.kwargs["timeout"], 3600)

    def test_cancel_during_part_raises_cancelled(self):
        cancel = threading.Event()

        def respond(request):
            cancel.set()
            return _reply("part answer")

        with FakeOpenAI() as fake:
            fake.set_chat_response(respond)
            with self.assertRaises(digest.Cancelled):
                digest.consolidate(
                    TWO_PART_TEXT,
                    "x",
                    cfg=_cfg(fake.base_url),
                    part_tokens=TWO_PART_BUDGET,
                    cancel=cancel,
                )
        self.assertEqual(len(fake.requests), 1)

    def test_cancel_between_parts(self):
        for run in (digest.consolidate, digest.transform):
            with self.subTest(run=run.__name__):
                cancel = threading.Event()

                def chat_then_cancel(*args, **kwargs):
                    cancel.set()  # the user cancels right after part 1 came back
                    return {"message": {"content": "p1"}, "timings": {}, "finish_reason": "stop"}

                with mock.patch.object(client, "chat", side_effect=chat_then_cancel) as chat:
                    with self.assertRaises(digest.Cancelled):
                        run(
                            TWO_PART_TEXT,
                            "x",
                            cfg=_cfg("http://unused"),
                            part_tokens=TWO_PART_BUDGET,
                            cancel=cancel,
                        )
                self.assertEqual(chat.call_count, 1)

    def test_qwen_cancelled_raises_cancelled(self):
        with mock.patch.object(client, "chat", side_effect=client.QwenCancelled("stop")):
            with self.assertRaises(digest.Cancelled):
                digest.consolidate("a\n", "x", cfg=_cfg("http://unused"))


if __name__ == "__main__":
    unittest.main()

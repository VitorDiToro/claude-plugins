"""Tests for the digest engine: line numbering, parts and the model calls.

The model is the in-process ``FakeOpenAI``; part budgets are kept tiny so no
test sends a realistic, multi-thousand-token payload.

Run with::

    cd qwen-local/mcp && python3 -m unittest discover -s tests -p 'test_*.py'
"""

import http.client
import json
import re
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


def _digits(first, last):
    """Digit-only lines, which the local model's tokenizer splits one digit per token."""
    return "".join("{}\n".format(i) for i in range(first, last + 1))


def _no_tokenize():
    """Patch ``client.tokenize`` to answer as a server without ``/tokenize`` does."""
    return mock.patch.object(client, "tokenize", return_value=None)


def _echo_first_line(request):
    """A consolidate reply: the first line of a part's material, or "final" for the join."""
    user = _user(("", request))
    if "\n\nMaterial (" not in user:
        return _reply("final")
    return _reply(user.split("):\n", 1)[1].split("\n", 1)[0])


def _echo_text(request):
    """A transform reply: the request's text, unchanged."""
    return _reply(_user(("", request)).split(":\n", 2)[2])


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
                with _no_tokenize(), mock.patch.object(client, "chat", side_effect=exc):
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
        with _no_tokenize(), mock.patch.object(client, "chat", return_value={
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

                with _no_tokenize(), \
                        mock.patch.object(client, "chat", side_effect=chat_then_cancel) as chat:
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
        with _no_tokenize(), \
                mock.patch.object(client, "chat", side_effect=client.QwenCancelled("stop")):
            with self.assertRaises(digest.Cancelled):
                digest.consolidate("a\n", "x", cfg=_cfg("http://unused"))


class EmptyReplyTest(unittest.TestCase):
    """A reply with no text for material that has some: thinking used up the budget."""

    NO_CONTENT = {"choices": [{"message": {"role": "assistant"}, "finish_reason": "length"}]}

    def test_empty_reply_is_its_own_unavailable(self):
        self.assertTrue(issubclass(digest.EmptyReply, digest.ModelUnavailable))
        for reply in (_reply("", "length"), _reply(" \n\t"), self.NO_CONTENT):
            with self.subTest(reply=reply):
                with FakeOpenAI(chat_response=reply) as fake:
                    with self.assertRaises(digest.EmptyReply):
                        digest.consolidate("a\n", "x", cfg=_cfg(fake.base_url))
                    with self.assertRaises(digest.EmptyReply):
                        digest.transform("a\n", "x", cfg=_cfg(fake.base_url))

    def test_empty_partial_never_reaches_the_reduce(self):
        for empty_part in (1, 2):
            with self.subTest(empty_part=empty_part):
                with FakeOpenAI() as fake:
                    fake.set_chat_response(lambda request: _reply(
                        "" if len(fake.requests) == empty_part else "L1: line 1"
                    ))
                    with self.assertRaises(digest.EmptyReply):
                        digest.consolidate(TWO_PART_TEXT, "x", cfg=_cfg(fake.base_url),
                                           part_tokens=TWO_PART_BUDGET)
                self.assertEqual(len(fake.requests), empty_part)  # no reduce request

    def test_empty_reduce_raises(self):
        with FakeOpenAI() as fake:
            fake.set_chat_response(lambda request: _reply("" if len(fake.requests) == 3 else "p"))
            with self.assertRaises(digest.EmptyReply):
                digest.consolidate(TWO_PART_TEXT, "x", cfg=_cfg(fake.base_url),
                                   part_tokens=TWO_PART_BUDGET)
        self.assertEqual(len(fake.requests), 3)

    def test_empty_part_of_a_transform_raises(self):
        text = "para one\n\npara two\n\npara three\n"
        with FakeOpenAI() as fake:
            fake.set_chat_response(lambda request: _reply("" if len(fake.requests) == 2 else "T"))
            with self.assertRaises(digest.EmptyReply):
                digest.transform(text, "translate", cfg=_cfg(fake.base_url), part_tokens=4)
        self.assertEqual(len(fake.requests), 2)

    def test_blank_part_may_come_back_empty(self):
        text = "aaaa\n" + "\n" * 10 + "bbbb\n"

        def upper(request):
            chunk = _user(("", request)).split(":\n", 2)[2]
            return _reply(chunk.upper() if chunk.strip() else "")

        with FakeOpenAI(chat_response=upper) as fake:
            result = digest.transform(text, "upper-case", cfg=_cfg(fake.base_url), part_tokens=2)
        blank = [r for r in fake.requests if not _user(r).split(":\n", 2)[2].strip()]
        self.assertTrue(blank)
        self.assertEqual(result["text"], text.upper())


class ThinkAllowanceTest(unittest.TestCase):
    def test_constant(self):
        self.assertEqual(digest.THINK_ALLOWANCE, 8192)

    def test_consolidate_requests_get_the_allowance(self):
        with FakeOpenAI(chat_response=_reply("ok")) as fake:
            digest.consolidate("a\n", "x", cfg=_cfg(fake.base_url), think=True)
            digest.consolidate("a\n", "x", cfg=_cfg(fake.base_url), think=True, long_output=True)
            digest.consolidate(TWO_PART_TEXT, "x", cfg=_cfg(fake.base_url), think=True,
                               part_tokens=TWO_PART_BUDGET)
            digest.consolidate("a\n", "x", cfg=_cfg(fake.base_url))
        limits = [body["max_tokens"] for _, body in fake.requests]
        self.assertEqual(limits, [4096 + 8192, 16384 + 8192] + [4096 + 8192] * 3 + [4096])

    def test_transform_requests_get_the_allowance(self):
        text = "x" * 105_000 + "\n"  # capped at 60 000 without thinking
        with FakeOpenAI(chat_response=_reply("y")) as fake:
            digest.transform("para one\n", "x", cfg=_cfg(fake.base_url), think=True)
            digest.transform(text, "x", cfg=_cfg(fake.base_url), think=True)
        limits = [body["max_tokens"] for _, body in fake.requests]
        self.assertEqual(limits, [2 * files.estimate_tokens("para one\n") + 1024 + 8192,
                                  60_000 + 8192])

    def test_cut_short_warning_names_the_limit_sent(self):
        with FakeOpenAI(chat_response=_reply("cut", "length")) as fake:
            result = digest.consolidate("a\n", "x", cfg=_cfg(fake.base_url), think=True)
        self.assertIn(str(4096 + 8192), result["warnings"][0])


class CalibrationTest(unittest.TestCase):
    def test_calibrated_split_for_digit_heavy_text(self):
        text = _digits(1, 2000)
        numbered = digest.number_lines(text)
        budget = 1000
        estimated = len(digest.split_parts(numbered, budget))  # characters / 3.5
        limit = 4000  # fits a calibrated part, not a part sized by the old estimate
        self.assertGreater(len(digest.CONSOLIDATE_SYSTEM) + budget * 3.5, limit)
        with FakeOpenAI(tokens_per_char=1.0, context_limit=limit,
                        chat_response=_reply("found")) as fake:
            result = digest.consolidate(
                text, "find 1234", cfg=_cfg(fake.base_url, max_parts=100), part_tokens=budget
            )
        self.assertEqual(result["text"], "found")
        self.assertEqual(fake.tokenize_requests, [{"content": numbered}])
        # At one token per character, ~3.5 times more parts than the old estimate gave.
        self.assertGreaterEqual(result["parts"], 3 * estimated)
        self.assertLessEqual(result["parts"], 4 * estimated + 1)
        # Every request fitted: none was refused and re-split.
        self.assertEqual(len(fake.requests), result["parts"] + 1)
        for _, body in fake.requests:
            self.assertLessEqual(fake.tokens(body), limit)
        for _, body in fake.requests[:-1]:
            material = body["messages"][-1]["content"].split("):\n", 1)[1]
            self.assertLessEqual(len(material), budget * 0.9)

    def test_calibrated_too_large_checked_before_any_request(self):
        text = _digits(1, 2000)
        numbered = digest.number_lines(text)
        estimated = len(digest.split_parts(numbered, 1000))
        with FakeOpenAI(tokens_per_char=1.0) as fake:
            with self.assertRaises(digest.TooLarge) as ctx:
                digest.consolidate(
                    text, "x", cfg=_cfg(fake.base_url, max_parts=estimated), part_tokens=1000
                )
        self.assertGreater(ctx.exception.parts_needed, estimated)
        self.assertEqual(ctx.exception.est_tokens, len(numbered))  # the real count
        self.assertEqual(fake.requests, [])

    def test_transform_max_tokens_uses_calibrated_estimate(self):
        text = "7" * 700 + "\n"
        with FakeOpenAI(tokens_per_char=1.0, chat_response=_reply("y")) as fake:
            digest.transform(text, "upper-case", cfg=_cfg(fake.base_url))
        self.assertEqual(fake.tokenize_requests, [{"content": text}])  # not numbered
        self.assertEqual(fake.requests[0][1]["max_tokens"], 2 * 701 + 1024)

    def test_large_text_measured_on_three_samples(self):
        calls = []

        def count(sample, *, base_url, timeout=60.0):
            calls.append(sample)
            return len(sample) // 2  # two characters per token

        whole = _digits(1, 150_000)  # ~1 MB
        large = _digits(1, 200_000)  # over 1 MB
        self.assertLessEqual(len(whole), 1_000_000)
        self.assertGreater(len(large), 1_000_000)
        with mock.patch.object(client, "tokenize", side_effect=count), \
                mock.patch.object(client, "chat") as chat:
            with self.assertRaises(digest.TooLarge) as small_ctx:
                digest.transform(whole, "x", cfg=_cfg("http://unused", max_parts=1))
            self.assertEqual(calls, [whole])
            calls.clear()
            with self.assertRaises(digest.TooLarge) as large_ctx:
                digest.transform(large, "x", cfg=_cfg("http://unused", max_parts=1))
        chat.assert_not_called()
        self.assertEqual(small_ctx.exception.est_tokens, len(whole) // 2)
        self.assertEqual([len(sample) for sample in calls], [200_000] * 3)
        # Evenly spaced: from the start, the middle and the end.
        step = (len(large) - 200_000) // 2
        self.assertEqual(calls, [large[k * step:k * step + 200_000] for k in range(3)])
        self.assertLessEqual(len(large) - (2 * step + 200_000), 1)
        self.assertEqual(large_ctx.exception.est_tokens, round(len(large) / 2))

    def test_tokenize_down_is_unavailable(self):
        closed = _cfg("http://127.0.0.1:{}".format(_closed_port()))
        with mock.patch.object(client, "chat") as chat:
            with self.assertRaises(digest.ModelUnavailable):
                digest.consolidate(TWO_PART_TEXT, "x", cfg=closed)
            with self.assertRaises(digest.ModelUnavailable):
                digest.transform(TWO_PART_TEXT, "x", cfg=closed)
        chat.assert_not_called()


class OverflowTest(unittest.TestCase):
    """Parts sized by the old estimate (no ``/tokenize``) that the server refuses."""

    def test_overflow_resplits_instead_of_unavailable(self):
        text = _lines(1, 400)
        numbered = digest.number_lines(text)
        limit = 800  # holds a quarter of the material, not a half
        with FakeOpenAI(context_limit=limit, chat_response=_echo_first_line) as fake:
            result = digest.consolidate(text, "x", cfg=_cfg(fake.base_url))
        self.assertEqual(result["text"], "final")
        self.assertGreaterEqual(result["parts"], 4)
        refused = [body for _, body in fake.requests if fake.tokens(body) > limit]
        accepted = [body for _, body in fake.requests if fake.tokens(body) <= limit]
        self.assertGreaterEqual(len(refused), 3)  # the whole, then both halves
        self.assertEqual(len(accepted), result["parts"] + 1)
        # The parts cover the lines in order, and the join labels each with its range.
        reduce = accepted[-1]["messages"][-1]["content"]
        self.assertIn("read in {} parts".format(result["parts"]), reduce)
        labels = re.findall(r"Answer for part (\d+) of (\d+), lines (\d+)-(\d+):\n(.*)", reduce)
        self.assertEqual(len(labels), result["parts"])
        expected_first = 1
        for k, (part, total, first, last, answer) in enumerate(labels, 1):
            self.assertEqual((int(part), int(total)), (k, result["parts"]))
            self.assertEqual(int(first), expected_first)
            self.assertEqual(answer, "L{0}: line {0}".format(first))
            expected_first = int(last) + 1
        self.assertEqual(expected_first, 401)
        sent = "".join(body["messages"][-1]["content"].split("):\n", 1)[1]
                       for body in accepted[:-1])
        self.assertEqual(sent, numbered)

    def test_transform_overflow_resplits_and_keeps_text(self):
        paragraph = "Some words here,  with  spacing\n\n"
        for text in (paragraph * 180 + "tail  \n", "x" * 6000):  # lines; one long line
            with self.subTest(lines=text.count("\n")):
                with FakeOpenAI(context_limit=900, chat_response=_echo_text) as fake:
                    result = digest.transform(text, "x", cfg=_cfg(fake.base_url))
                self.assertEqual(result["text"], text)
                self.assertGreaterEqual(result["parts"], 4)  # a half does not fit either
                refused = [body for _, body in fake.requests if fake.tokens(body) > 900]
                self.assertEqual(len(fake.requests), result["parts"] + len(refused))
                self.assertGreaterEqual(len(refused), 3)

    def test_overflow_beyond_max_parts_is_too_large(self):
        text = _lines(1, 400)
        for run, limit in ((digest.consolidate, 800), (digest.transform, 500)):
            with self.subTest(run=run.__name__):
                with FakeOpenAI(context_limit=limit, chat_response=_echo_text) as fake:
                    with self.assertRaises(digest.TooLarge) as ctx:
                        run(text, "x", cfg=_cfg(fake.base_url, max_parts=2))
                self.assertGreater(ctx.exception.parts_needed, 2)
                self.assertGreater(ctx.exception.est_tokens, 0)

    def test_reduce_overflow_is_too_large(self):
        def chat(messages, **kwargs):
            if "read in 2 parts" in messages[-1]["content"]:
                raise client.QwenContextExceeded("the join does not fit")
            return {"message": {"content": "p"}, "timings": {}, "finish_reason": "stop"}

        with _no_tokenize(), mock.patch.object(client, "chat", side_effect=chat):
            with self.assertRaises(digest.TooLarge):
                digest.consolidate(
                    TWO_PART_TEXT, "x", cfg=_cfg("http://unused"), part_tokens=TWO_PART_BUDGET
                )


if __name__ == "__main__":
    unittest.main()

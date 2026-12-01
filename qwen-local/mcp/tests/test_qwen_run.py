"""Tests for the ``qwen_run`` tool and the result format shared by the tools.

The model is the in-process ``FakeOpenAI`` (or a closed port, for "model
down"). Every test runs bash with ``HOME`` pointing at a temporary folder with
an empty ``.bashrc`` and ``QWEN_LOCAL_RUNS`` pointing at a temporary store, so
nothing depends on the real user's shell setup and nothing is written into the
repository.

Run with::

    cd qwen-local/mcp && python3 -m unittest discover -s tests -p 'test_*.py'
"""

import json
import os
import socket
import tempfile
import threading
import time
import unittest
from unittest import mock

import digest
import run
import server
from fake_openai import FakeOpenAI

ANSWER = "L1234: 1234 is the line you asked about."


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


def _seq(first, last):
    return "".join("{}\n".format(i) for i in range(first, last + 1))


def _header(result):
    """The ``key=value`` pairs of a result's first line."""
    first = result.split("\n", 1)[0]
    prefix = "[qwen-local] "
    assert first.startswith(prefix), first
    pairs = {}
    for token in first[len(prefix):].split(" "):
        key, _, value = token.partition("=")
        pairs[key] = value
    return pairs


def _body(result):
    return result.split("\n\n", 1)[1]


def _call(arguments):
    """Call ``qwen_run`` through the JSON-RPC dispatcher; return the ``result``."""
    request = {
        "jsonrpc": "2.0",
        "id": 7,
        "method": "tools/call",
        "params": {"name": "qwen_run", "arguments": arguments},
    }
    return server.dispatch(request)["result"]


class QwenRunTestBase(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        home = os.path.join(tmp.name, "home")
        os.mkdir(home)
        open(os.path.join(home, ".bashrc"), "w", encoding="utf-8").close()
        self.work = os.path.join(tmp.name, "work")
        os.mkdir(self.work)
        self.runs = os.path.join(tmp.name, "runs")
        environ = mock.patch.dict(os.environ, {
            "HOME": home,
            "QWEN_LOCAL_RUNS": self.runs,
            "QWEN_LOCAL_URL": "http://127.0.0.1:{}".format(_closed_port()),
        })
        environ.start()
        self.addCleanup(environ.stop)
        for name in ("QWEN_LOCAL_RAW_MAX", "QWEN_LOCAL_CMD_TIMEOUT", "QWEN_LOCAL_MAX_PARTS",
                     "HISTFILE"):
            os.environ.pop(name, None)

    def fake(self, **kwargs):
        """Start a ``FakeOpenAI`` for this test and point ``QWEN_LOCAL_URL`` at it."""
        fake = FakeOpenAI(**kwargs).start()
        self.addCleanup(fake.stop)
        os.environ["QWEN_LOCAL_URL"] = fake.base_url
        return fake

    def qwen_run(self, command, instruction="what matters?", **kwargs):
        kwargs.setdefault("cwd", self.work)
        return server.qwen_run(command, instruction, **kwargs)

    def records(self):
        with open(os.path.join(self.runs, "runs.jsonl"), encoding="utf-8") as handle:
            return [json.loads(line) for line in handle]

    def read_log(self, result):
        with open(_header(result)["log"], encoding="utf-8") as handle:
            return handle.read()


class QwenRunTest(QwenRunTestBase):
    def test_small_output_returned_raw_no_model_call(self):
        fake = self.fake(chat_response=_reply(ANSWER))
        result = self.qwen_run("echo hi")
        header = _header(result)
        self.assertEqual((header["exit"], header["source"]), ("0", "raw"))
        self.assertEqual((header["lines"], header["chars"]), ("1", "3"))
        self.assertEqual(_body(result), "hi\n")
        self.assertNotIn("Read by the local model", result)
        self.assertEqual(fake.requests, [])

    def test_empty_output(self):
        fake = self.fake(chat_response=_reply(ANSWER))
        result = self.qwen_run("true")
        self.assertEqual(_header(result)["source"], "raw")
        self.assertEqual(_body(result), "(no output)")
        self.assertEqual(fake.requests, [])

    def test_large_output_goes_to_model(self):
        fake = self.fake(chat_response=_reply(ANSWER))
        result = self.qwen_run("seq 1 5000", "which line says 1234?")
        header = _header(result)
        self.assertEqual(header["source"], "local-model")
        self.assertEqual(header["exit"], "0")
        self.assertEqual(header["parts"], "1")
        self.assertEqual(header["lines"], "5000")
        self.assertEqual(header["chars"], str(len(_seq(1, 5000))))
        self.assertIn("tokens~", header)
        self.assertEqual(
            result.split("\n")[1],
            "Read by the local model — verify the cited lines in the log before acting on them.",
        )
        self.assertEqual(_body(result), ANSWER)
        self.assertEqual(self.read_log(result).split("\n")[1233], "1234")
        self.assertEqual(len(fake.requests), 1)
        user = fake.requests[0][1]["messages"][-1]["content"]
        self.assertIn("L1234: 1234\n", user)
        self.assertIn("which line says 1234?", user)

    def test_answer_not_shorter_returns_output(self):
        fake = self.fake(chat_response=_reply("x" * 9000))
        result = self.qwen_run("seq 1 2000")  # 8893 characters
        header = _header(result)
        self.assertEqual((header["source"], header["note"]), ("raw", "answer-not-shorter"))
        self.assertNotIn("parts", header)
        self.assertEqual(_body(result), _seq(1, 2000))
        self.assertNotIn(server.VERIFY_LINE, result)
        self.assertEqual(len(fake.requests), 1)
        self.assertEqual(self.records()[-1]["source"], "raw")
        self.assertEqual(self.records()[-1]["note"], "answer-not-shorter")

    def test_long_answer_kept_over_30k_or_with_output_path(self):
        fake = self.fake(chat_response=_reply("x" * 40_000))
        result = self.qwen_run("seq 1 7000")  # 33 893 characters: over the inline limit
        self.assertEqual(_header(result)["source"], "local-model")
        self.assertEqual(_body(result), "x" * 40_000)
        fake.set_chat_response(_reply("x" * 9000))
        target = os.path.join(self.work, "out.md")
        result = self.qwen_run("seq 1 2000", output_path=target)
        self.assertEqual(_header(result)["written"], target)
        with open(target, encoding="utf-8") as handle:
            self.assertEqual(handle.read(), "x" * 9000)

    def test_model_warning_goes_to_note(self):
        self.fake(chat_response=_reply(ANSWER, finish_reason="length"))
        result = self.qwen_run("seq 1 5000")
        self.assertIn("note=", result.split("\n", 1)[0])
        self.assertIn("output limit", result.split("\n", 1)[0])

    def test_offline_inline_under_30k(self):
        result = self.qwen_run("seq 1 3000")
        header = _header(result)
        self.assertEqual(header["source"], "raw")
        self.assertEqual(header["note"], "local-model-unavailable")
        self.assertIn(_seq(1, 3000), result)
        self.assertIn("Do not rerun this command", result)
        self.assertIn("continue without qwen-local", result)
        self.assertNotIn("Read by the local model", result)

    def test_offline_preview_over_30k(self):
        result = self.qwen_run("seq 1 20000")
        header = _header(result)
        self.assertEqual(header["source"], "raw")
        self.assertEqual(header["note"], "local-model-unavailable")
        body = _body(result)
        output = _seq(1, 20000)
        self.assertIn(output[: server.OFFLINE_PREVIEW], body)
        self.assertNotIn(output[: server.OFFLINE_PREVIEW + 1], body)
        self.assertIn(header["log"], body)
        self.assertLess(len(body), server.OFFLINE_PREVIEW + 600)
        self.assertIn("Do not rerun this command", body)

    def test_model_error_midway_falls_back(self):
        fake = None

        def first_part_then_fail(request):
            fake.chat_status = 500  # every later request fails
            return _reply("PARTIAL-ANSWER")

        fake = self.fake(chat_response=first_part_then_fail)
        result = self.qwen_run("seq 1 30000")  # two parts of ~80K tokens
        self.assertEqual(len(fake.requests), 2)
        header = _header(result)
        self.assertEqual((header["source"], header["note"]), ("raw", "local-model-unavailable"))
        self.assertNotIn("PARTIAL-ANSWER", result)
        self.assertIn(header["log"], _body(result))

    def test_empty_reply_returns_output_and_keeps_plugin(self):
        fake = self.fake(chat_response=_reply("", finish_reason="length"))
        result = self.qwen_run("seq 1 3000", think=True)
        header, body = _header(result), _body(result)
        self.assertEqual((header["source"], header["note"]), ("raw", "local-model-empty-reply"))
        self.assertIn(_seq(1, 3000), body)
        self.assertIn("empty answer", body)
        self.assertIn("still available", body)
        self.assertIn("think=false", body)
        self.assertIn("Do not rerun this command", body)
        self.assertNotIn("continue without qwen-local", body)
        self.assertNotIn(server.VERIFY_LINE, result)
        self.assertEqual(fake.requests[0][1]["max_tokens"],
                         digest.CONSOLIDATE_MAX_TOKENS + digest.THINK_ALLOWANCE)
        self.assertEqual(self.records()[-1]["note"], "local-model-empty-reply")

    def test_empty_reply_with_output_path_writes_nothing(self):
        self.fake(chat_response=_reply("   \n"))
        target = os.path.join(self.work, "out.md")
        result = self.qwen_run("seq 1 3000", output_path=target)
        self.assertEqual(_header(result)["note"], "local-model-empty-reply")
        self.assertNotIn("written", _header(result))
        self.assertIn("Nothing was written to {}".format(target), result)
        self.assertFalse(os.path.exists(target))

    def test_model_http_error_falls_back(self):
        self.fake(chat_status=500)
        result = self.qwen_run("seq 1 3000")
        self.assertEqual(_header(result)["note"], "local-model-unavailable")
        self.assertIn(_seq(1, 3000), result)

    def test_digit_heavy_output_sized_by_real_tokens(self):
        # The local model's tokenizer counts every digit: numbered, this output is one
        # token per character, ~3.5 times what characters / 3.5 estimates.
        fake = self.fake(chat_response=_reply(ANSWER), tokens_per_char=1.0,
                         context_limit=131072)
        result = self.qwen_run("seq 1 20000", "What is on line 12345?")
        header = _header(result)
        self.assertEqual((header["source"], header["parts"]), ("local-model", "4"))
        self.assertEqual(_body(result), ANSWER)
        self.assertEqual(len(fake.requests), 5)  # four parts and the join, none refused
        for _, body in fake.requests:
            self.assertLessEqual(fake.tokens(body), 131072)

    def test_context_overflow_is_not_model_down(self):
        # Without /tokenize, parts are sized by the estimate; one the server refuses
        # is split and sent again, instead of reading as "model unavailable".
        fake = self.fake(chat_response=_reply(ANSWER), context_limit=50_000)
        result = self.qwen_run("seq 1 20000")
        header = _header(result)
        self.assertEqual((header["source"], header["parts"]), ("local-model", "2"))
        self.assertNotIn("note", header)
        self.assertEqual(_body(result), ANSWER)
        self.assertEqual(len(fake.requests), 4)  # refused whole, two halves, the join

    def test_too_large(self):
        fake = self.fake(chat_response=_reply(ANSWER))
        os.environ["QWEN_LOCAL_MAX_PARTS"] = "1"
        result = self.qwen_run("seq 1 60000")
        header = _header(result)
        self.assertEqual((header["exit"], header["source"], header["note"]),
                         ("0", "none", "too-large"))
        self.assertEqual(header["lines"], "60000")
        self.assertIn(header["log"], _body(result))
        self.assertIn("grep", _body(result))
        self.assertNotIn("59999", result)
        self.assertEqual(fake.requests, [])
        self.assertEqual(self.records()[-1]["source"], "none")

    def test_output_over_the_bound_not_measured_or_sent(self):
        fake = self.fake(chat_response=_reply(ANSWER), tokens_per_char=0.3)
        os.environ["QWEN_LOCAL_MAX_PARTS"] = "1"  # at most 320 000 characters
        result = self.qwen_run("seq 1 70000")  # 408 894 characters
        header, body = _header(result), _body(result)
        self.assertEqual((header["source"], header["note"]), ("none", "too-large"))
        self.assertIn("408,894 characters", body)
        self.assertIn("320,000 characters", body)
        self.assertIn(header["log"], body)
        self.assertIn("grep", body)
        self.assertEqual(fake.tokenize_requests, [])
        self.assertEqual(fake.requests, [])
        self.assertEqual(len(self.read_log(result)), 408_894)

    def test_timeout_reported(self):
        result = self.qwen_run("echo started; sleep 5; echo never", timeout_s=1)
        header = _header(result)
        self.assertEqual((header["exit"], header["source"]), ("timeout", "raw"))
        self.assertEqual(_body(result), "started\n")
        self.assertEqual(self.records()[-1]["exit"], "timeout")

    def test_timeout_clamped_to_max(self):
        self.qwen_run("true", timeout_s=99999)
        self.qwen_run("true", timeout_s=0)
        self.assertEqual([r["timeout_s"] for r in self.records()],
                         [server.CMD_TIMEOUT_MAX, 1])
        self.assertEqual(server.CMD_TIMEOUT_MAX, 3600)

    def test_timeout_defaults_to_config(self):
        os.environ["QWEN_LOCAL_CMD_TIMEOUT"] = "42"
        self.qwen_run("true")
        self.assertEqual(self.records()[-1]["timeout_s"], 42)

    def test_output_path_writes_file_and_returns_sample(self):
        answer = "".join("{:04d} ".format(i) for i in range(400))  # 2000 characters
        fake = self.fake(chat_response=_reply(answer))
        target = os.path.join(self.work, "reports", "out.md")
        result = self.qwen_run("echo small", "write a report", output_path=target)
        with open(target, encoding="utf-8") as handle:
            self.assertEqual(handle.read(), answer)
        header = _header(result)
        self.assertEqual((header["source"], header["written"]), ("local-model", target))
        self.assertIn(answer[:200], result)
        self.assertNotIn(answer[:301], result)
        self.assertLess(len(_body(result)), 300 + 400)
        # Small output still goes to the model, asked for a full-length answer.
        self.assertEqual(len(fake.requests), 1)
        self.assertEqual(fake.requests[0][1]["max_tokens"], digest.LONG_OUTPUT_MAX_TOKENS)
        self.assertEqual(self.records()[-1]["output_path"], target)

    def test_output_path_model_down_writes_nothing(self):
        target = os.path.join(self.work, "out.md")
        result = self.qwen_run("seq 1 3000", output_path=target)
        self.assertEqual(_header(result)["note"], "local-model-unavailable")
        self.assertNotIn("written", _header(result))
        self.assertIn(_seq(1, 3000), result)
        self.assertFalse(os.path.exists(target))

    def test_output_path_existing_refused_before_running(self):
        fake = self.fake(chat_response=_reply(ANSWER))
        target = os.path.join(self.work, "out.md")
        with open(target, "w", encoding="utf-8") as handle:
            handle.write("keep me")
        result = _call({"command": "touch marker", "instruction": "x",
                        "cwd": self.work, "output_path": target})
        self.assertTrue(result.get("isError"))
        text = result["content"][0]["text"]
        self.assertIn("overwrite", text)
        self.assertNotIn("Traceback", text)
        self.assertFalse(os.path.exists(os.path.join(self.work, "marker")))
        self.assertEqual(fake.requests, [])
        self.assertFalse(os.path.exists(self.runs))
        with open(target, encoding="utf-8") as handle:
            self.assertEqual(handle.read(), "keep me")

    def test_output_path_sensitive_refused_before_running(self):
        result = _call({"command": "touch marker", "instruction": "x", "cwd": self.work,
                        "output_path": os.path.join(self.work, ".env.out")})
        self.assertTrue(result.get("isError"))
        self.assertFalse(os.path.exists(os.path.join(self.work, "marker")))

    @unittest.skipIf(os.geteuid() == 0, "root may write to any folder")
    def test_output_path_unwritable_refused_before_running(self):
        fake = self.fake(chat_response=_reply(ANSWER))
        locked = os.path.join(self.work, "locked")
        os.mkdir(locked)
        os.chmod(locked, 0o555)
        self.addCleanup(os.chmod, locked, 0o755)
        result = _call({"command": "touch marker", "instruction": "x", "cwd": self.work,
                        "output_path": os.path.join(locked, "out.md")})
        self.assertTrue(result.get("isError"))
        self.assertIn("not writable", result["content"][0]["text"])
        self.assertFalse(os.path.exists(os.path.join(self.work, "marker")))
        self.assertEqual(fake.requests, [])

    @unittest.skipIf(os.geteuid() == 0, "root may write to any folder")
    def test_write_failure_returns_answer_inline(self):
        # The folder is writable when checked; the command itself locks it, so
        # writing the answer fails only after the command and the model ran.
        self.fake(chat_response=_reply(ANSWER))
        folder = os.path.join(self.work, "reports")
        os.mkdir(folder)
        self.addCleanup(os.chmod, folder, 0o755)
        target = os.path.join(folder, "out.md")
        result = self.qwen_run("seq 1 10; chmod 555 reports", output_path=target)
        first, second = result.split("\n")[:2]
        self.assertIn("source=local-model", first)
        self.assertIn('note="write-failed: ', first)
        self.assertIn("Permission denied", first)
        self.assertNotIn("written=", first)
        self.assertEqual(second, server.VERIFY_LINE)
        self.assertEqual(_body(result), ANSWER)
        self.assertFalse(os.path.exists(target))
        (entry,) = self.records()
        self.assertEqual(entry["source"], "local-model")
        self.assertIn("write-failed", entry["note"])
        self.assertEqual(entry["output_path"], target)

    def test_bad_cwd_returns_error_result(self):
        for cwd in (os.path.join(self.work, "missing"), os.path.join(self.work, "a-file")):
            if cwd.endswith("a-file"):
                open(cwd, "w", encoding="utf-8").close()
            with self.subTest(cwd=cwd):
                result = _call({"command": "true", "instruction": "x", "cwd": cwd})
                self.assertTrue(result.get("isError"))
                text = result["content"][0]["text"]
                self.assertIn("cwd", text)
                self.assertIn(cwd, text)
                self.assertNotIn("Traceback", text)

    def test_runs_jsonl_and_gitignore(self):
        result = self.qwen_run("echo hi; exit 3")
        with open(os.path.join(self.runs, ".gitignore"), encoding="utf-8") as handle:
            self.assertEqual(handle.read(), "*\n")
        (entry,) = self.records()
        self.assertEqual(entry["tool"], "qwen_run")
        self.assertEqual(entry["command"], "echo hi; exit 3")
        self.assertEqual(entry["cwd"], self.work)
        self.assertEqual(entry["exit"], 3)
        self.assertEqual(entry["source"], "raw")
        self.assertEqual(entry["log"], _header(result)["log"])
        self.assertEqual(_header(result)["exit"], "3")
        for key in ("timeout_s", "duration_s", "chars", "parts", "output_path"):
            self.assertIn(key, entry)

    def test_signal_exit_is_128_plus_n(self):
        killed = run.CommandResult(exit_code=-9, timed_out=False, cancelled=False,
                                   output="x\n", duration_s=0.1, truncated=False)
        with mock.patch.object(run, "execute", return_value=killed):
            result = self.qwen_run("anything")
        self.assertEqual(_header(result)["exit"], "137")
        self.assertEqual(self.records()[-1]["exit"], 137)

    def test_truncated_output_noted(self):
        output = "x\n" + run.TRUNCATION_MARKER + "\n"
        truncated = run.CommandResult(exit_code=0, timed_out=False, cancelled=False,
                                      output=output, duration_s=0.1, truncated=True)
        with mock.patch.object(run, "execute", return_value=truncated):
            result = self.qwen_run("anything")
        self.assertEqual(_header(result)["note"], "output-truncated-64MiB")

    def test_truncated_note_combined_with_model_down(self):
        output = "x\n" * 5000 + run.TRUNCATION_MARKER + "\n"
        truncated = run.CommandResult(exit_code=0, timed_out=False, cancelled=False,
                                      output=output, duration_s=0.1, truncated=True)
        with mock.patch.object(run, "execute", return_value=truncated):
            result = self.qwen_run("anything")
        first = result.split("\n", 1)[0]
        self.assertIn("output-truncated-64MiB", first)
        self.assertIn("local-model-unavailable", first)

    def test_cancel_ends_command_without_model_call(self):
        fake = self.fake(chat_response=_reply(ANSWER))
        cancel = threading.Event()
        timer = threading.Timer(0.5, cancel.set)
        timer.start()
        self.addCleanup(timer.join)
        self.addCleanup(timer.cancel)
        started = time.monotonic()
        self.qwen_run("seq 1 5000; sleep 30", cancel=cancel)
        self.assertLess(time.monotonic() - started, 8)
        self.assertEqual(fake.requests, [])

    def test_cwd_defaults_to_server_cwd(self):
        result = self.qwen_run("pwd -P", cwd=None)
        self.assertEqual(_body(result), os.path.realpath(os.getcwd()) + "\n")
        self.assertEqual(self.records()[-1]["cwd"], os.getcwd())


class RegistrationTest(unittest.TestCase):
    def test_qwen_run_is_cancellable(self):
        tool = server.TOOLS["qwen_run"]
        self.assertTrue(tool.cancellable)
        self.assertEqual(tool.schema["required"], ["command", "instruction"])
        self.assertIn("do not rerun the command", tool.description)


class FormatResultTest(unittest.TestCase):
    def test_raw_header_and_body(self):
        text = server.format_result({"exit": 0, "source": "raw", "lines": 1}, "hi\n")
        self.assertEqual(text, "[qwen-local] exit=0 source=raw lines=1\n\nhi\n")

    def test_local_model_adds_verify_line(self):
        text = server.format_result({"source": "local-model", "tokens~": 5}, "answer")
        self.assertEqual(
            text,
            "[qwen-local] source=local-model tokens~=5\n"
            "Read by the local model — verify the cited lines in the log before acting on them.\n"
            "\nanswer",
        )

    def test_local_model_verify_line_can_be_replaced(self):
        text = server.format_result({"source": "local-model"}, "x", verify="Spot-check it.")
        self.assertEqual(text, "[qwen-local] source=local-model\nSpot-check it.\n\nx")
        self.assertEqual(server.format_result({"source": "raw"}, "x", verify="Spot-check it."),
                         "[qwen-local] source=raw\n\nx")

    def test_none_values_are_left_out_and_spaces_quoted(self):
        text = server.format_result(
            {"exit": "timeout", "parts": None, "note": "a b; c"}, "body"
        )
        self.assertEqual(text.split("\n", 1)[0], '[qwen-local] exit=timeout note="a b; c"')


if __name__ == "__main__":
    unittest.main()

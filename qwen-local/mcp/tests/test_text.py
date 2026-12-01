"""Tests for the text-delegation tools: ``qwen_ask`` and ``qwen_read_files``.

Run with::

    cd qwen-local/mcp && python3 -m unittest discover -s tests -p 'test_*.py'
"""

import json
import os
import tempfile
import unittest
from contextlib import contextmanager

import files
import server
from fake_openai import FakeOpenAI


@contextmanager
def env(**overrides):
    """Temporarily set/clear environment variables, restoring them afterwards."""
    saved = {k: os.environ.get(k) for k in overrides}
    try:
        for k, v in overrides.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        yield
    finally:
        for k, v in saved.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v


def _assistant(content, timings=None):
    """A canned OpenAI chat-completion payload returning ``content``."""
    return {
        "id": "chatcmpl-fake",
        "object": "chat.completion",
        "model": "qwen3.6",
        "choices": [
            {
                "index": 0,
                "message": {"role": "assistant", "content": content},
                "finish_reason": "stop",
            }
        ],
        "timings": timings if timings is not None else {"prompt_n": 1},
    }


def _bodies(fake):
    """Parsed request bodies the fake server received for chat completions."""
    return [body for path, body in fake.requests if path.rstrip("/") == "/v1/chat/completions"]


class AskTest(unittest.TestCase):
    def test_ask_round_trip(self):
        with FakeOpenAI() as fake:
            fake.set_chat_response(_assistant("ok", {"predicted_n": 2}))
            with env(QWEN_LOCAL_URL=fake.base_url, QWEN_LOCAL_MODEL="qwen3.6"):
                result = server.qwen_ask("hi")
        self.assertIn("ok", result["text"])
        self.assertIn("timings", result)
        self.assertEqual(result["timings"], {"predicted_n": 2})


class ReadFilesTest(unittest.TestCase):
    def test_read_files_within_root(self):
        marker = "SENTINEL_CONTENT_7f3a9c"
        with tempfile.TemporaryDirectory() as root:
            target = os.path.join(root, "note.txt")
            with open(target, "w", encoding="utf-8") as fh:
                fh.write(marker)
            with FakeOpenAI() as fake:
                fake.set_chat_response(_assistant("summary-done"))
                with env(QWEN_LOCAL_URL=fake.base_url, QWEN_LOCAL_ROOTS=root):
                    result = server.qwen_read_files([target], "summarize this")
            self.assertIn("summary-done", result["text"])
            bodies = _bodies(fake)
            self.assertEqual(len(bodies), 1)
            self.assertIn(marker, json.dumps(bodies[0]))

    def test_read_files_refuses_outside_roots(self):
        with tempfile.TemporaryDirectory() as root, tempfile.TemporaryDirectory() as other:
            outside = os.path.join(other, "secret_notes.txt")
            with open(outside, "w", encoding="utf-8") as fh:
                fh.write("data")
            with FakeOpenAI() as fake:
                with env(QWEN_LOCAL_URL=fake.base_url, QWEN_LOCAL_ROOTS=root):
                    result = server.qwen_read_files([outside], "read it")
                self.assertIn("error", result)
                self.assertIn("root", result["error"].lower())
                self.assertEqual(_bodies(fake), [])

    def test_read_files_refuses_sensitive(self):
        with tempfile.TemporaryDirectory() as root:
            for name in (".env", "id_rsa"):
                path = os.path.join(root, name)
                with open(path, "w", encoding="utf-8") as fh:
                    fh.write("secret=1")
                with FakeOpenAI() as fake:
                    with env(QWEN_LOCAL_URL=fake.base_url, QWEN_LOCAL_ROOTS=root):
                        result = server.qwen_read_files([path], "read it")
                    self.assertIn("error", result)
                    self.assertEqual(_bodies(fake), [])

    def test_read_files_refuses_traversal(self):
        with tempfile.TemporaryDirectory() as root:
            escape = os.path.join(root, "..", "..", "..", "..", "etc", "passwd")
            with FakeOpenAI() as fake:
                with env(QWEN_LOCAL_URL=fake.base_url, QWEN_LOCAL_ROOTS=root):
                    result = server.qwen_read_files([escape], "read it")
                self.assertIn("error", result)
                self.assertIn("root", result["error"].lower())
                self.assertEqual(_bodies(fake), [])

    def test_read_files_over_budget(self):
        with tempfile.TemporaryDirectory() as root:
            target = os.path.join(root, "big.txt")
            with open(target, "w", encoding="utf-8") as fh:
                fh.write("a" * 400_000)  # ~114k estimated tokens, over the 110k budget
            with FakeOpenAI() as fake:
                with env(QWEN_LOCAL_URL=fake.base_url, QWEN_LOCAL_ROOTS=root):
                    result = server.qwen_read_files([target], "summarize this")
                self.assertIn("error", result)
                self.assertIn("110000", result["error"].replace("_", ""))
                self.assertEqual(_bodies(fake), [])


class FilesUnitTest(unittest.TestCase):
    def test_estimate_tokens_formula(self):
        self.assertEqual(files.estimate_tokens("a" * 350), 100)
        self.assertEqual(files.estimate_tokens(""), 0)

    def test_gather_concatenates_contents(self):
        with tempfile.TemporaryDirectory() as root:
            a = os.path.join(root, "a.txt")
            b = os.path.join(root, "b.txt")
            with open(a, "w", encoding="utf-8") as fh:
                fh.write("AAA")
            with open(b, "w", encoding="utf-8") as fh:
                fh.write("BBB")
            bundle = files.gather([a, b], [root])
        self.assertIn("AAA", bundle)
        self.assertIn("BBB", bundle)

    def test_gather_raises_outside_roots(self):
        with tempfile.TemporaryDirectory() as root, tempfile.TemporaryDirectory() as other:
            path = os.path.join(other, "x.txt")
            with open(path, "w", encoding="utf-8") as fh:
                fh.write("x")
            with self.assertRaises(PermissionError):
                files.gather([path], [root])

    def test_gather_raises_sensitive_component(self):
        with tempfile.TemporaryDirectory() as root:
            sub = os.path.join(root, ".ssh")
            os.mkdir(sub)
            path = os.path.join(sub, "known_hosts")
            with open(path, "w", encoding="utf-8") as fh:
                fh.write("x")
            with self.assertRaises(PermissionError):
                files.gather([path], [root])


if __name__ == "__main__":
    unittest.main()

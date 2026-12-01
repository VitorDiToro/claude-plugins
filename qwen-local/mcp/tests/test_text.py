"""Tests for the ``qwen_read_files`` tool and its ``files`` helpers.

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


class ReadFilesTest(unittest.TestCase):
    def test_read_files_round_trip(self):
        marker = "SENTINEL_CONTENT_7f3a9c"
        with tempfile.TemporaryDirectory() as tmp:
            target = os.path.join(tmp, "note.txt")
            with open(target, "w", encoding="utf-8") as fh:
                fh.write(marker)
            with FakeOpenAI() as fake:
                fake.set_chat_response(_assistant("summary-done"))
                with env(QWEN_LOCAL_URL=fake.base_url):
                    result = server.qwen_read_files([target], "summarize this")
            self.assertIn("summary-done", result["text"])
            bodies = _bodies(fake)
            self.assertEqual(len(bodies), 1)
            self.assertIn(marker, json.dumps(bodies[0]))

    def test_read_files_outside_cwd_allowed(self):
        with tempfile.TemporaryDirectory() as data, tempfile.TemporaryDirectory() as elsewhere:
            path = os.path.join(data, "notes.txt")
            with open(path, "w", encoding="utf-8") as fh:
                fh.write("data")
            previous = os.getcwd()
            os.chdir(elsewhere)
            try:
                with FakeOpenAI() as fake:
                    fake.set_chat_response(_assistant("ANSWER"))
                    with env(QWEN_LOCAL_URL=fake.base_url):
                        result = server.qwen_read_files([path], "x")
            finally:
                os.chdir(previous)
        self.assertIn("ANSWER", json.dumps(result))

    def test_read_files_refuses_sensitive(self):
        with tempfile.TemporaryDirectory() as tmp:
            for name in (".env", "id_rsa"):
                path = os.path.join(tmp, name)
                with open(path, "w", encoding="utf-8") as fh:
                    fh.write("secret=1")
                with FakeOpenAI() as fake:
                    with env(QWEN_LOCAL_URL=fake.base_url):
                        result = server.qwen_read_files([path], "read it")
                    self.assertIn("error", result)
                    self.assertEqual(_bodies(fake), [])

    def test_read_files_over_budget(self):
        with tempfile.TemporaryDirectory() as tmp:
            target = os.path.join(tmp, "big.txt")
            with open(target, "w", encoding="utf-8") as fh:
                fh.write("a" * 400_000)  # ~114k estimated tokens, over the 110k budget
            with FakeOpenAI() as fake:
                with env(QWEN_LOCAL_URL=fake.base_url):
                    result = server.qwen_read_files([target], "summarize this")
                self.assertIn("error", result)
                self.assertIn("110000", result["error"].replace("_", ""))
                self.assertEqual(_bodies(fake), [])


class FilesUnitTest(unittest.TestCase):
    def test_estimate_tokens_formula(self):
        self.assertEqual(files.estimate_tokens("a" * 350), 100)
        self.assertEqual(files.estimate_tokens(""), 0)

    def test_gather_concatenates_contents(self):
        with tempfile.TemporaryDirectory() as tmp:
            a = os.path.join(tmp, "a.txt")
            b = os.path.join(tmp, "b.txt")
            with open(a, "w", encoding="utf-8") as fh:
                fh.write("AAA")
            with open(b, "w", encoding="utf-8") as fh:
                fh.write("BBB")
            bundle = files.gather([a, b])
        self.assertIn("AAA", bundle)
        self.assertIn("BBB", bundle)

    def test_gather_raises_sensitive_component(self):
        with tempfile.TemporaryDirectory() as tmp:
            sub = os.path.join(tmp, ".ssh")
            os.mkdir(sub)
            path = os.path.join(sub, "known_hosts")
            with open(path, "w", encoding="utf-8") as fh:
                fh.write("x")
            with self.assertRaises(PermissionError):
                files.gather([path])

    def test_is_sensitive_is_public(self):
        with tempfile.TemporaryDirectory() as tmp:
            self.assertTrue(files.is_sensitive(os.path.join(tmp, ".env")))
            self.assertTrue(files.is_sensitive(os.path.join(tmp, "id_rsa")))
            self.assertFalse(files.is_sensitive(os.path.join(tmp, "notes.txt")))

    def test_is_sensitive_resolves_symlinks(self):
        with tempfile.TemporaryDirectory() as tmp:
            target = os.path.join(tmp, ".env")
            with open(target, "w", encoding="utf-8") as fh:
                fh.write("secret=1")
            link = os.path.join(tmp, "notes.txt")
            os.symlink(target, link)
            self.assertTrue(files.is_sensitive(link))


if __name__ == "__main__":
    unittest.main()

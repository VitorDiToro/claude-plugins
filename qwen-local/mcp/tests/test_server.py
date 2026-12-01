"""Tests for the qwen-local MCP server: config, client, status tool, registry.

Run with::

    cd qwen-local/mcp && python3 -m unittest discover -s tests -p 'test_*.py'
"""

import json
import os
import socket
import unittest
from contextlib import contextmanager

import client
import config
import server
from fake_openai import FakeOpenAI

LIST_REQ = {"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {}}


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


def _closed_port():
    """Bind then release a port, returning a number nothing is listening on."""
    s = socket.socket()
    try:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]
    finally:
        s.close()


class ToolListTest(unittest.TestCase):
    def test_toollist_is_final_three(self):
        names = {t["name"] for t in server.dispatch(LIST_REQ)["result"]["tools"]}
        self.assertEqual(names, {"qwen_status", "qwen_run", "qwen_read_files"})


class StatusTest(unittest.TestCase):
    def test_status_up(self):
        with FakeOpenAI(models=["qwen3.6"]) as fake:
            with env(QWEN_LOCAL_URL=fake.base_url, QWEN_LOCAL_MODEL="qwen3.6"):
                result = server.qwen_status()
        self.assertTrue(result["up"])
        self.assertEqual(result["model"], "qwen3.6")
        self.assertIn("pdftotext", {p["binary"] for p in result["prereqs"]})
        self.assertNotIn("tools_available", result)
        self.assertNotIn("hint", result)

    def test_status_up_reports_context(self):
        with FakeOpenAI(models=["qwen3.6"], n_ctx=131072) as fake:
            with env(QWEN_LOCAL_URL=fake.base_url):
                result = server.qwen_status()
        self.assertEqual(result["context"], 131072)

    def test_status_down(self):
        port = _closed_port()
        with env(QWEN_LOCAL_URL=f"http://127.0.0.1:{port}"):
            result = server.qwen_status()
        self.assertFalse(result["up"])
        self.assertIn("serve.sh", json.dumps(result))
        self.assertNotIn("context", result)
        self.assertIn("pdftotext", {p["binary"] for p in result["prereqs"]})


class ContextSizeTest(unittest.TestCase):
    def test_context_size_reads_meta_n_ctx(self):
        with FakeOpenAI(n_ctx=131072) as fake:
            self.assertEqual(client.context_size(fake.base_url), 131072)

    def test_context_size_none_when_absent(self):
        with FakeOpenAI() as fake:
            self.assertIsNone(client.context_size(fake.base_url))

    def test_context_size_raises_when_down(self):
        with self.assertRaises(client.QwenConnectionError):
            client.context_size(f"http://127.0.0.1:{_closed_port()}")


class ConfigTest(unittest.TestCase):
    def test_config_strips_v1(self):
        with env(QWEN_LOCAL_URL="http://x:8080/v1"):
            cfg = config.load()
        self.assertTrue(cfg.base_url.endswith(":8080"))
        self.assertNotIn("/v1", cfg.base_url)

    def test_config_defaults(self):
        cfg = config.load({})
        self.assertEqual((cfg.runs_dir, cfg.raw_max, cfg.cmd_timeout, cfg.max_parts),
                         ("./.qwen-local", 7000, 600, 8))
        # Exactly these settings; the old security-oriented ones are gone.
        self.assertEqual(
            set(config.Config.__slots__),
            {"base_url", "model", "runs_dir", "raw_max", "cmd_timeout", "max_parts"},
        )

    def test_config_int_override_and_bad_value(self):
        self.assertEqual(config.load({"QWEN_LOCAL_RAW_MAX": "9000"}).raw_max, 9000)
        self.assertEqual(config.load({"QWEN_LOCAL_RAW_MAX": "abc"}).raw_max, 7000)
        overrides = config.load({
            "QWEN_LOCAL_RUNS": "/tmp/runs",
            "QWEN_LOCAL_CMD_TIMEOUT": "30",
            "QWEN_LOCAL_MAX_PARTS": "2",
        })
        self.assertEqual((overrides.runs_dir, overrides.cmd_timeout, overrides.max_parts),
                         ("/tmp/runs", 30, 2))


if __name__ == "__main__":
    unittest.main()

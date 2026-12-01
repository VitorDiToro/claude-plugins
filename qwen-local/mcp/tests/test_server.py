"""Tests for the qwen-local MCP server skeleton: config, status tool, registry.

Run with::

    cd qwen-local/mcp && python3 -m unittest discover -s tests -p 'test_*.py'
"""

import json
import os
import socket
import unittest
from contextlib import contextmanager

import config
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


def _closed_port():
    """Bind then release a port, returning a number nothing is listening on."""
    s = socket.socket()
    try:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]
    finally:
        s.close()


class ToolListTest(unittest.TestCase):
    def test_toollist_has_status(self):
        request = {"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {}}
        response = server.dispatch(request)
        names = [t["name"] for t in response["result"]["tools"]]
        self.assertIn("qwen_status", names)


class StatusTest(unittest.TestCase):
    def test_status_up(self):
        with FakeOpenAI(models=["qwen3.6"]) as fake:
            with env(QWEN_LOCAL_URL=fake.base_url, QWEN_LOCAL_MODEL="qwen3.6"):
                result = server.qwen_status()
        self.assertTrue(result["up"])
        self.assertEqual(result["model"], "qwen3.6")

    def test_status_down(self):
        port = _closed_port()
        with env(QWEN_LOCAL_URL=f"http://127.0.0.1:{port}"):
            result = server.qwen_status()
        self.assertFalse(result["up"])
        self.assertIn("serve.sh", json.dumps(result))


class ConfigTest(unittest.TestCase):
    def test_config_strips_v1(self):
        with env(QWEN_LOCAL_URL="http://x:8080/v1"):
            cfg = config.load()
        self.assertTrue(cfg.base_url.endswith(":8080"))
        self.assertNotIn("/v1", cfg.base_url)


if __name__ == "__main__":
    unittest.main()

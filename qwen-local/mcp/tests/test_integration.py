"""Integration test against the real local model server (llama-server).

Skipped when nothing answers on ``QWEN_LOCAL_URL`` (default
``http://127.0.0.1:8080``). Bash runs with ``HOME`` pointing at a temporary
folder with an empty ``.bashrc``, and ``QWEN_LOCAL_RUNS`` points at a temporary
store, so nothing is written into the repository.

Run with::

    cd qwen-local/mcp && python3 -m unittest discover -s tests -p 'test_integration.py'
"""

import os
import tempfile
import unittest
from unittest import mock

import client
import config
import server


def _server_up():
    """Whether the configured local model server answers."""
    try:
        client.context_size(config.load().base_url)
    except ConnectionError:
        return False
    return True


@unittest.skipUnless(_server_up(), "no local model server answers on QWEN_LOCAL_URL")
class RealServerTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        home = os.path.join(tmp.name, "home")
        os.mkdir(home)
        open(os.path.join(home, ".bashrc"), "w", encoding="utf-8").close()
        self.work = os.path.join(tmp.name, "work")
        os.mkdir(self.work)
        environ = mock.patch.dict(os.environ, {
            "HOME": home,
            "QWEN_LOCAL_RUNS": os.path.join(tmp.name, "runs"),
        })
        environ.start()
        self.addCleanup(environ.stop)
        for name in ("QWEN_LOCAL_RAW_MAX", "QWEN_LOCAL_CMD_TIMEOUT", "QWEN_LOCAL_MAX_PARTS",
                     "HISTFILE"):
            os.environ.pop(name, None)

    def test_qwen_run_answers_about_long_output(self):
        result = server.qwen_run(
            "seq 1 3000",
            "What is printed on line 1234? Reply with the value only.",
            cwd=self.work,
        )
        header, _, body = result.partition("\n\n")
        self.assertIn("source=local-model", header)
        self.assertIn("1234", body)


if __name__ == "__main__":
    unittest.main()

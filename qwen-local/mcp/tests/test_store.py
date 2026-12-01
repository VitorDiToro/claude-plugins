"""Tests for the ``.qwen-local/`` store: logs, run records and retention.

Run with::

    cd qwen-local/mcp && python3 -m unittest discover -s tests -p 'test_*.py'
"""

import json
import os
import subprocess
import sys
import tempfile
import time
import unittest

import store

DAY = 24 * 60 * 60
MCP_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _read(path):
    with open(path, encoding="utf-8") as handle:
        return handle.read()


def _old_log(root, name, age_days):
    """Create ``root/out/<name>.log`` with an mtime ``age_days`` in the past."""
    path = os.path.join(root, "out", name + ".log")
    with open(path, "w", encoding="utf-8") as handle:
        handle.write(name)
    stamp = time.time() - age_days * DAY
    os.utime(path, (stamp, stamp))
    return path


class StoreTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = os.path.join(self._tmp.name, ".qwen-local")
        self.store = store.Store(self.root)

    def tearDown(self):
        self._tmp.cleanup()

    def test_ensure_creates_gitignore_star(self):
        self.store.ensure()
        self.assertEqual(_read(os.path.join(self.root, ".gitignore")), "*\n")
        self.assertTrue(os.path.isdir(os.path.join(self.root, "out")))

    def test_write_log_returns_absolute_path_with_content(self):
        self.store.ensure()
        text = "first line\nsegunda linha ç\n"
        path = self.store.write_log("20261201-120000-abcdef", text)
        self.assertTrue(os.path.isabs(path))
        self.assertEqual(
            path, os.path.join(os.path.abspath(self.root), "out", "20261201-120000-abcdef.log")
        )
        self.assertEqual(_read(path), text)

    def test_append_run_jsonl(self):
        self.store.ensure()
        self.store.append_run({"tool": "qwen_run", "exit": 0})
        self.store.append_run({"tool": "qwen_read_files", "parts": 2})
        lines = _read(os.path.join(self.root, "runs.jsonl")).splitlines()
        self.assertEqual(len(lines), 2)
        records = [json.loads(line) for line in lines]
        self.assertEqual(records[0]["tool"], "qwen_run")
        self.assertEqual(records[1]["parts"], 2)
        for record in records:
            self.assertRegex(record["time"], r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}")

    def test_prune_removes_older_than_7_days(self):
        self.store.ensure()
        old = _old_log(self.root, "old", 8)
        recent = _old_log(self.root, "recent", 6)
        self.assertEqual(self.store.prune(), 1)
        self.assertFalse(os.path.exists(old))
        self.assertTrue(os.path.exists(recent))

    def test_prune_missing_root_is_noop(self):
        self.assertEqual(self.store.prune(), 0)
        self.assertFalse(os.path.exists(self.root))

    def test_new_id_format_and_unique(self):
        ids = [self.store.new_id() for _ in range(100)]
        for rec_id in ids:
            self.assertRegex(rec_id, r"^\d{8}-\d{6}-[0-9a-f]{6}$")
        self.assertEqual(len(set(ids)), 100)

    def test_server_start_prunes_old_logs(self):
        self.store.ensure()
        old = _old_log(self.root, "old", 8)
        recent = _old_log(self.root, "recent", 1)
        env = dict(os.environ, QWEN_LOCAL_RUNS=self.root)
        proc = subprocess.run(
            [sys.executable, "server.py"],
            cwd=MCP_DIR,
            env=env,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            timeout=30,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertFalse(os.path.exists(old))
        self.assertTrue(os.path.exists(recent))


if __name__ == "__main__":
    unittest.main()

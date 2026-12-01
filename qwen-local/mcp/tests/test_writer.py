"""Tests for writing results to files: target checks, atomic writes, mirrored paths.

Run with::

    cd qwen-local/mcp && python3 -m unittest discover -s tests -p 'test_*.py'
"""

import os
import tempfile
import unittest
from unittest import mock

import writer


def _read(path):
    with open(path, encoding="utf-8", newline="") as handle:
        return handle.read()


class CheckTargetTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = tmp.name

    def test_check_target_refuses_existing_without_overwrite(self):
        path = os.path.join(self.tmp, "out.md")
        with open(path, "w", encoding="utf-8") as handle:
            handle.write("old")
        with self.assertRaises(writer.WriteRefused) as caught:
            writer.check_target(path, overwrite=False)
        self.assertIn("overwrite", str(caught.exception))
        self.assertEqual(writer.check_target(path, overwrite=True), path)

    def test_check_target_new_path_is_absolute(self):
        relative = os.path.relpath(os.path.join(self.tmp, "new", "out.md"))
        self.assertEqual(
            writer.check_target(relative, overwrite=False),
            os.path.join(self.tmp, "new", "out.md"),
        )

    def test_check_target_refuses_sensitive(self):
        home = os.path.join(self.tmp, "home")
        os.mkdir(home)
        with mock.patch.dict(os.environ, {"HOME": home}):
            for path in ("~/.ssh/out.md", os.path.join(self.tmp, "proj", ".env.out")):
                with self.subTest(path=path):
                    with self.assertRaises(writer.WriteRefused) as caught:
                        writer.check_target(path, overwrite=True)
                    self.assertIn("sensitive", str(caught.exception))
        self.assertFalse(os.path.exists(os.path.join(home, ".ssh")))

    def test_check_target_refuses_existing_directory(self):
        with self.assertRaises(writer.WriteRefused) as caught:
            writer.check_target(self.tmp, overwrite=True)
        self.assertIn("directory", str(caught.exception))

    @unittest.skipIf(os.geteuid() == 0, "root may write to any folder")
    def test_check_target_refuses_unwritable_folder(self):
        locked = os.path.join(self.tmp, "locked")
        os.mkdir(locked)
        existing = os.path.join(locked, "old.md")
        open(existing, "w", encoding="utf-8").close()
        os.chmod(locked, 0o555)
        self.addCleanup(os.chmod, locked, 0o755)
        for path, overwrite in ((os.path.join(locked, "out.md"), False),
                                (os.path.join(locked, "sub", "out.md"), False),
                                (existing, True)):
            with self.subTest(path=path):
                with self.assertRaises(writer.WriteRefused) as caught:
                    writer.check_target(path, overwrite=overwrite)
                self.assertIn("not writable", str(caught.exception))

    def test_check_target_refuses_file_as_parent(self):
        a_file = os.path.join(self.tmp, "a-file")
        open(a_file, "w", encoding="utf-8").close()
        with self.assertRaises(writer.WriteRefused):
            writer.check_target(os.path.join(a_file, "sub", "out.md"), overwrite=True)


class WriteTextTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = tmp.name

    def test_write_text_creates_parents_atomically(self):
        path = os.path.join(self.tmp, "a", "b", "out.md")
        text = "first\nsegunda ç\r\nthird"
        info = writer.write_text(path, text)
        self.assertEqual(info, {"path": path, "lines": 3, "chars": len(text)})
        self.assertEqual(_read(path), text)
        self.assertEqual(os.listdir(os.path.dirname(path)), ["out.md"])

    def test_write_text_replaces_existing_file(self):
        path = os.path.join(self.tmp, "out.md")
        writer.write_text(path, "old\n")
        writer.write_text(path, "new\n")
        self.assertEqual(_read(path), "new\n")
        self.assertEqual(os.listdir(self.tmp), ["out.md"])

    def test_write_text_honors_umask(self):
        path = os.path.join(self.tmp, "out.md")
        writer.write_text(path, "x")
        mask = os.umask(0o022)
        os.umask(mask)
        self.assertEqual(os.stat(path).st_mode & 0o777, 0o666 & ~mask)

    def test_write_text_failure_leaves_no_temp_file(self):
        path = os.path.join(self.tmp, "out.md")
        with mock.patch.object(writer.os, "replace", side_effect=OSError("boom")):
            with self.assertRaises(OSError):
                writer.write_text(path, "x")
        self.assertEqual(os.listdir(self.tmp), [])


class HelpersTest(unittest.TestCase):
    def test_mirror_path(self):
        self.assertEqual(writer.mirror_path("/a/docs/x/y.md", "/a/docs", "/o"), "/o/x/y.md")

    def test_sample_truncates(self):
        self.assertEqual(writer.sample("short"), "short")
        text = "".join("{:04d} ".format(i) for i in range(400))  # 2000 characters
        cut = writer.sample(text)
        self.assertLessEqual(len(cut), 300)
        self.assertTrue(text.startswith(cut.rstrip("…")))
        self.assertTrue(cut.endswith("…"))
        self.assertLessEqual(len(writer.sample(text, n=50)), 50)

    def test_count_lines(self):
        self.assertEqual(writer.count_lines(""), 0)
        self.assertEqual(writer.count_lines("a"), 1)
        self.assertEqual(writer.count_lines("a\n"), 1)
        self.assertEqual(writer.count_lines("a\nb"), 2)
        self.assertEqual(writer.count_lines("a\n\n"), 2)


if __name__ == "__main__":
    unittest.main()

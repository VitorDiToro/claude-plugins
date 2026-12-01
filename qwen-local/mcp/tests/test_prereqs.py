"""Tests for the command-line prerequisites report (``prereqs``).

Run with::

    cd qwen-local/mcp && python3 -m unittest discover -s tests -p 'test_*.py'
"""

import os
import stat
import tempfile
import unittest
from unittest import mock

import prereqs


class PrereqsTest(unittest.TestCase):
    def test_prereqs_order_and_levels(self):
        self.assertEqual(
            [(p.binary, p.level) for p in prereqs.PREREQS],
            [
                ("bash", "required"),
                ("pdftotext", "recommended"),
                ("pandoc", "recommended"),
                ("man", "recommended"),
                ("tesseract", "optional"),
                ("rg", "suggested"),
                ("jq", "suggested"),
            ],
        )

    def test_missing_message_names_both_packages(self):
        msg = prereqs.missing_message("pdftotext")
        self.assertIn("poppler", msg)
        self.assertIn("poppler-utils", msg)
        self.assertEqual(
            msg,
            "pdftotext is not installed (PDF → text): install poppler (Arch) "
            "or poppler-utils (Debian/Ubuntu)",
        )

    def test_check_reports_installed_from_path(self):
        with tempfile.TemporaryDirectory() as bindir:
            pandoc = os.path.join(bindir, "pandoc")
            with open(pandoc, "w", encoding="utf-8") as fh:
                fh.write("#!/bin/sh\n")
            os.chmod(pandoc, os.stat(pandoc).st_mode | stat.S_IXUSR)
            with mock.patch.dict(os.environ, {"PATH": bindir}):
                report = prereqs.check()
        by_bin = {p["binary"]: p["installed"] for p in report}
        self.assertTrue(by_bin["pandoc"])
        self.assertFalse(by_bin["pdftotext"])

    def test_check_entries_carry_all_fields(self):
        entry = prereqs.check()[0]
        self.assertEqual(
            set(entry),
            {"binary", "arch", "debian", "purpose", "level", "installed"},
        )


if __name__ == "__main__":
    unittest.main()

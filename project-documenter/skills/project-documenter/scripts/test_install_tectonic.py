"""Tests for install_tectonic.sh. No network: a local archive replaces the download."""
import os
import subprocess
import tempfile
import unittest
from pathlib import Path

SCRIPT = Path(__file__).with_name("install_tectonic.sh")


class InstallTectonicTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.tmp = Path(self._tmp.name)
        self.dest = self.tmp / "bin"
        self.dest.mkdir()
        self.archive = self.tmp / "tectonic.tar.gz"
        self.archive.write_bytes(b"not the real archive")

    def run_script(self, **env):
        return subprocess.run(
            ["bash", str(SCRIPT), str(self.dest)],
            env={**os.environ, **env}, capture_output=True, text=True)

    def test_bad_checksum_installs_nothing(self):
        r = self.run_script(TECTONIC_ARCHIVE=str(self.archive), TECTONIC_PLATFORM="x86_64-linux")
        self.assertEqual(r.returncode, 1, r.stderr)
        self.assertIn("checksum", r.stderr)
        self.assertEqual(os.listdir(self.dest), [])

    def test_unsupported_platform(self):
        r = self.run_script(TECTONIC_ARCHIVE=str(self.archive), TECTONIC_PLATFORM="riscv64-linux")
        self.assertEqual(r.returncode, 2, r.stderr)
        self.assertIn("riscv64-linux", r.stderr)


if __name__ == "__main__":
    unittest.main()

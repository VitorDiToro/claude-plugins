"""Tests for the draw.io export in build.sh."""
import hashlib
import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

from tests.helpers import ASSETS, SCRIPTS, build, has_latex, make_doc, make_markdown_doc, pdf_text, raster_images

BROWSERS = ("google-chrome", "google-chrome-stable", "chromium", "chromium-browser", "microsoft-edge")
NO_EXPORTER = {"DOC_DRAWIO": "none", "DOC_CHROME": "none"}


def viewer_reachable():
    try:
        socket.create_connection(("viewer.diagrams.net", 443), timeout=10).close()
        return True
    except OSError:
        return False


CAN_EXPORT = any(map(shutil.which, BROWSERS)) and viewer_reachable()


class DrawioCase(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.tmp = Path(self._tmp.name)

    def add_drawio(self, doc, user_edited=False):
        """Generate flow.drawio from flow.dot and record it in the manifest, as docproject.py does."""
        drawio = doc / "diagrams/flow.drawio"
        subprocess.run([sys.executable, str(SCRIPTS / "dot2drawio.py"), str(doc / "diagrams/flow.dot"), str(drawio)],
                       check=True, capture_output=True)
        digest = hashlib.sha256(drawio.read_bytes()).hexdigest()
        (doc / "manifest.json").write_text(json.dumps({"schema": 1, "sections": {"01-vocabulary": {"outputs": {
            "diagrams/flow.drawio": {"sha256": digest, "user_edited": user_edited}}}}}))
        return drawio

    def rename_database(self, drawio):
        drawio.write_text(drawio.read_text().replace("Database", "Ledger"))


@unittest.skipUnless(CAN_EXPORT, "needs Chrome and access to viewer.diagrams.net")
class ExportTest(DrawioCase):
    def test_chrome_export_is_vector(self):
        doc = make_doc(self.tmp / "d")
        self.add_drawio(doc)
        build(doc, DOC_DRAWIO="none", DOC_ENGINE="none")
        self.assertEqual(raster_images(doc / "diagrams/flow.pdf"), 0)
        self.assertIn("Database", pdf_text(doc / "diagrams/flow.pdf"))
        self.assertIn("Skia", (doc / "diagrams/flow.pdf").read_bytes().decode("latin-1"))   # Chrome, not Graphviz

    @unittest.skipUnless(has_latex(), "no LaTeX engine installed")
    def test_edit_shows_up_after_rebuild(self):
        doc = make_doc(self.tmp / "d")
        drawio = self.add_drawio(doc)
        self.assertEqual(build(doc, DOC_DRAWIO="none").returncode, 0)
        self.rename_database(drawio)
        r = build(doc, DOC_DRAWIO="none")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("Ledger", pdf_text(doc / "technical.pdf"))

    def test_export_works_with_awkward_folders(self):
        """Chrome limits the length of its socket path, and a # in a file URL starts a fragment."""
        temporary = self.tmp / ("t" * 90)
        temporary.mkdir()
        doc = make_doc(self.tmp / "My C# app 100%" / "d")
        self.add_drawio(doc)
        r = build(doc, DOC_DRAWIO="none", DOC_ENGINE="none", TMPDIR=str(temporary))
        self.assertNotIn("drawio-fallback", r.stdout + r.stderr)
        self.assertIn("Skia", (doc / "diagrams/flow.pdf").read_bytes().decode("latin-1"))
        self.assertEqual(list(temporary.iterdir()), [])

    def test_markdown_drawio_becomes_svg(self):
        doc = make_markdown_doc(self.tmp / "d")
        self.add_drawio(doc)
        r = build(doc, DOC_DRAWIO="none")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("<svg", (doc / "diagrams/flow.svg").read_text())
        self.assertEqual(list(doc.rglob("*.pdf")), [])

    def test_sequence_template_exports_every_message(self):
        doc = make_markdown_doc(self.tmp / "d")
        (doc / "technical.md").rename(doc / "technical.tex")          # PDF output, so text can be read
        shutil.copy(ASSETS / "sequence.drawio", doc / "diagrams/sequence.drawio")
        build(doc, DOC_DRAWIO="none", DOC_ENGINE="none")
        text = pdf_text(doc / "diagrams/sequence.pdf")
        for label in ("Client", "API Server", "Database", "POST /api/orders", "201 Created"):
            self.assertIn(label, text)


class FallbackTest(DrawioCase):
    def setUp(self):
        super().setUp()
        self.doc = make_markdown_doc(self.tmp / "d")      # same diagram code, no LaTeX needed

    def test_blank_export_is_a_failure(self):
        """Offline, Chrome exits 0 and writes an empty page."""
        self.add_drawio(self.doc)
        (self.doc / "diagrams/flow.dot").unlink()
        stub = self.tmp / "chrome"
        stub.write_text('#!/bin/sh\nfor a in "$@"; do case "$a" in --print-to-pdf=*) '
                        'printf "%%PDF-1.4 /Title (page.html)" > "${a#*=}";; esac; done\n')
        stub.chmod(0o755)
        r = build(self.doc, DOC_DRAWIO="none", DOC_CHROME=str(stub))
        self.assertEqual(r.returncode, 2)
        self.assertIn("could not export", r.stderr)

    def test_unedited_falls_back_to_dot_with_warning(self):
        self.add_drawio(self.doc)
        r = build(self.doc, **NO_EXPORTER)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("WARNING drawio-fallback flow", r.stdout)
        self.assertTrue((self.doc / "diagrams/flow.svg").exists())

    def test_fallback_is_retried_on_the_next_build(self):
        self.add_drawio(self.doc)
        build(self.doc, **NO_EXPORTER)
        self.assertIn("WARNING drawio-fallback flow", build(self.doc, **NO_EXPORTER).stdout)

    def test_edited_without_exporter_stops(self):
        self.rename_database(self.add_drawio(self.doc))
        r = build(self.doc, **NO_EXPORTER)
        self.assertEqual(r.returncode, 2)
        self.assertIn("flow.drawio", r.stderr)

    def test_user_edited_flag_without_exporter_stops(self):
        self.add_drawio(self.doc, user_edited=True)
        self.assertEqual(build(self.doc, **NO_EXPORTER).returncode, 2)

    def test_without_manifest_a_drawio_counts_as_edited(self):
        self.add_drawio(self.doc)
        (self.doc / "manifest.json").unlink()
        self.assertEqual(build(self.doc, **NO_EXPORTER).returncode, 2)

    def test_build_never_changes_manifest_or_drawio(self):
        drawio = self.add_drawio(self.doc)
        before = drawio.read_bytes(), (self.doc / "manifest.json").read_bytes()
        build(self.doc, **NO_EXPORTER)
        self.assertEqual(before, (drawio.read_bytes(), (self.doc / "manifest.json").read_bytes()))

    def svg(self):
        return (self.doc / "diagrams/flow.svg").read_text()

    def test_deleted_drawio_does_not_leave_its_image(self):
        build(self.doc)
        self.assertIn("Database", self.svg())
        (self.doc / "diagrams/flow.svg").write_text("<svg>Ledger</svg>")
        (self.doc / ".build/source-flow").write_text("diagrams/flow.drawio 1 1")   # as an export of the draw.io file leaves it
        build(self.doc)
        self.assertIn("Database", self.svg())

    def test_image_without_any_source_is_removed(self):
        build(self.doc)
        (self.doc / "diagrams/mine.svg").write_text("<svg/>")          # not made by build.sh
        (self.doc / "diagrams/flow.dot").unlink()
        r = build(self.doc)
        self.assertIn("WARNING diagram-without-source flow", r.stdout)
        self.assertFalse((self.doc / "diagrams/flow.svg").exists())
        self.assertTrue((self.doc / "diagrams/mine.svg").exists())

    def test_new_source_with_an_old_date_is_exported(self):
        build(self.doc)
        dot = self.doc / "diagrams/flow.dot"
        dot.write_text(dot.read_text().replace("Database", "Ledger"))
        os.utime(dot, (1000, 1000))
        build(self.doc)
        self.assertIn("Ledger", self.svg())

    def slow_browser(self):
        stub = self.tmp / "chrome"
        stub.write_text(f"""#!/bin/sh
sleep 47.5 &
echo $! >{self.tmp}/pid
for a in "$@"; do case "$a" in --user-data-dir=*) echo "${{a#*=}}" >{self.tmp}/folder;; esac; done
wait
""")
        stub.chmod(0o755)
        return str(stub)

    def assert_nothing_left(self):
        pid, folder = ((self.tmp / n).read_text().strip() for n in ("pid", "folder"))
        self.assertFalse(Path("/proc", pid).exists(), "the browser still runs")
        self.assertFalse(Path(folder).parent.exists(), folder)

    def test_browser_that_hangs_is_stopped_once_for_all_diagrams(self):
        self.add_drawio(self.doc)
        for ext in ("dot", "drawio"):
            shutil.copy(self.doc / f"diagrams/flow.{ext}", self.doc / f"diagrams/other.{ext}")
        manifest = json.loads((self.doc / "manifest.json").read_text())
        outputs = manifest["sections"]["01-vocabulary"]["outputs"]
        outputs["diagrams/other.drawio"] = outputs["diagrams/flow.drawio"]
        (self.doc / "manifest.json").write_text(json.dumps(manifest))
        start = time.time()
        r = build(self.doc, DOC_DRAWIO="none", DOC_CHROME=self.slow_browser(), DOC_EXPORT_SECONDS="2")
        self.assertLess(time.time() - start, 8)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("WARNING drawio-fallback flow", r.stdout)
        self.assertIn("WARNING drawio-fallback other", r.stdout)
        self.assert_nothing_left()

    def test_stopped_build_leaves_nothing_behind(self):
        self.add_drawio(self.doc)
        p = subprocess.Popen(["bash", str(self.doc / "build.sh")], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                             env={**os.environ, "DOC_DRAWIO": "none", "DOC_CHROME": self.slow_browser()})
        for _ in range(100):
            if (self.tmp / "folder").exists():
                break
            time.sleep(0.1)
        p.terminate()
        p.wait(timeout=10)
        time.sleep(0.3)
        self.assert_nothing_left()


if __name__ == "__main__":
    unittest.main()

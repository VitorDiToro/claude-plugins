"""Tests for ``files``: expanding paths, converting documents, the sensitive-path denylist.

Fake converters are small ``/bin/sh`` scripts in a temporary ``bin`` folder;
a test that uses them puts that folder alone on ``PATH``, so the real tools
are never picked up (and a tool left out of the folder is "not installed").

Run with::

    cd qwen-local/mcp && python3 -m unittest discover -s tests -p 'test_*.py'
"""

import bz2
import gzip
import http.server
import lzma
import os
import shutil
import tempfile
import threading
import unittest
from unittest import mock

import files


def _minimal_pdf(text):
    """A one-page PDF showing ``text`` (ASCII) in Helvetica, with a correct xref table."""
    stream = "BT /F1 24 Tf 20 60 Td ({}) Tj ET".format(text).encode("ascii")
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 300 144] /Contents 4 0 R "
        b"/Resources << /Font << /F1 5 0 R >> >> >>",
        b"<< /Length %d >>\nstream\n" % len(stream) + stream + b"\nendstream",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
    ]
    out = bytearray(b"%PDF-1.4\n")
    offsets = []
    for number, body in enumerate(objects, 1):
        offsets.append(len(out))
        out += b"%d 0 obj\n" % number + body + b"\nendobj\n"
    xref = len(out)
    out += b"xref\n0 %d\n0000000000 65535 f \n" % (len(objects) + 1)
    for offset in offsets:
        out += b"%010d 00000 n \n" % offset
    out += b"trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n" % (
        len(objects) + 1, xref
    )
    return bytes(out)


class FilesTestBase(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.d = os.path.join(tmp.name, "d")
        os.mkdir(self.d)
        self.bin = os.path.join(tmp.name, "bin")
        os.mkdir(self.bin)

    def write(self, rel, data):
        """Write ``data`` (text or bytes) to ``d/<rel>``, creating folders; return the path."""
        path = os.path.join(self.d, rel)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        if isinstance(data, bytes):
            with open(path, "wb") as handle:
                handle.write(data)
        else:
            with open(path, "w", encoding="utf-8") as handle:
                handle.write(data)
        return path

    def rel(self, path):
        return os.path.relpath(path, self.d)

    def fake_tool(self, name, script):
        """Put a ``/bin/sh`` script named ``name`` in the fake ``bin`` folder."""
        path = os.path.join(self.bin, name)
        with open(path, "w", encoding="utf-8") as handle:
            handle.write("#!/bin/sh\n" + script + "\n")
        os.chmod(path, 0o755)

    def only_fakes_on_path(self):
        patcher = mock.patch.dict(os.environ, {"PATH": self.bin})
        patcher.start()
        self.addCleanup(patcher.stop)


class ExpandTest(FilesTestBase):
    def test_expand_dir_recursive_skips_dirs_and_binaries(self):
        for skipped in (".git", "node_modules", ".venv", "__pycache__", ".qwen-local"):
            self.write(os.path.join(skipped, "x.md"), "hidden\n")
        self.write("a.md", "A\n")
        self.write("sub/b.tex", "B\n")
        self.write("img.png", b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR")
        found = files.expand([self.d])
        self.assertEqual({self.rel(f) for f, _ in found}, {"a.md", "sub/b.tex"})
        self.assertEqual({base for _, base in found}, {self.d})
        self.assertEqual(found, sorted(found))

    def test_expand_glob_recursive(self):
        self.write("docs/a.md", "A\n")
        self.write("docs/x/y/b.md", "B\n")
        self.write("docs/c.txt", "C\n")
        self.write("docs/node_modules/m.md", "M\n")
        found = files.expand([os.path.join(self.d, "docs/**/*.md")])
        self.assertEqual({self.rel(f) for f, _ in found}, {"docs/a.md", "docs/x/y/b.md"})
        self.assertEqual({base for _, base in found}, {os.path.join(self.d, "docs")})

    def test_expand_file_base_is_its_folder_and_duplicates_dropped(self):
        a = self.write("sub/a.md", "A\n")
        found = files.expand([a, os.path.join(self.d, "sub"), a])
        self.assertEqual(found, [(a, os.path.dirname(a))])

    def test_expand_nothing_matches_raises(self):
        pattern = os.path.join(self.d, "*.nope")
        with self.assertRaises(FileNotFoundError) as caught:
            files.expand([pattern])
        self.assertIn(pattern, str(caught.exception))
        missing = os.path.join(self.d, "missing.md")
        with self.assertRaises(FileNotFoundError) as caught:
            files.expand([missing])
        self.assertIn(missing, str(caught.exception))

    def test_explicit_sensitive_raises_and_walk_skips(self):
        env = self.write(".env", "TOKEN=1\n")
        hosts = self.write(".ssh/known_hosts", "x\n")
        self.write("notes.md", "N\n")
        for path in (env, hosts, os.path.dirname(hosts)):
            with self.subTest(path=path), self.assertRaises(PermissionError):
                files.expand([path])
        loaded = files.load([self.d])
        self.assertEqual([self.rel(doc.path) for doc in loaded.docs], ["notes.md"])
        self.assertIn((env, "sensitive"), loaded.skipped)
        self.assertIn((os.path.dirname(hosts), "sensitive"), loaded.skipped)

    def test_expand_leaves_out_excluded_folder(self):
        a = self.write("docs/a.md", "A\n")
        earlier = self.write("docs/en/a.md", "earlier output\n")
        en = os.path.realpath(os.path.dirname(earlier))
        for path in (os.path.join(self.d, "docs"), os.path.join(self.d, "docs/**/*.md")):
            with self.subTest(path=path):
                self.assertEqual([f for f, _ in files.expand([path], exclude=[en])], [a])
        # A folder that holds the walk's own start is not left out, nor an explicit file.
        holder = os.path.realpath(os.path.join(self.d, "docs"))
        self.assertEqual([f for f, _ in files.expand([os.path.dirname(earlier)],
                                                     exclude=[holder])], [earlier])
        self.assertEqual([f for f, _ in files.expand([earlier], exclude=[en])], [earlier])

    def test_explicit_qwen_local_log_allowed(self):
        log = self.write(".qwen-local/out/20261201-120000-abcdef.log", "previous output\n")
        self.assertEqual(files.expand([log]), [(log, os.path.dirname(log))])
        self.assertEqual(files.load([log]).docs[0].text, "previous output\n")


class ConvertTest(FilesTestBase):
    def test_convert_gz_xz_bz2(self):
        text = "line one\nlinha dois ç\n"
        for ext, module in ((".gz", gzip), (".xz", lzma), (".bz2", bz2)):
            with self.subTest(ext=ext):
                path = self.write("log" + ext, module.compress(text.encode("utf-8")))
                self.assertEqual(files.convert(path), text)
        # Compressed data has NUL bytes, but a convertible file is not binary.
        self.assertEqual(len(files.expand([self.d])), 3)

    def test_compressed_binary_is_skipped(self):
        path = self.write("backup.tar.gz", gzip.compress(b"name\x00\x00\x00data"))
        loaded = files.load([path])
        self.assertEqual(loaded.docs, [])
        self.assertIn("binary", loaded.skipped[0][1])

    def test_convert_pdf_uses_pdftotext(self):
        self.fake_tool("pdftotext", 'echo "PDFTEXT $@"')
        self.only_fakes_on_path()
        pdf = self.write("doc.pdf", b"%PDF-1.4 fake")
        self.assertEqual(files.convert(pdf), "PDFTEXT -layout {} -\n".format(pdf))

    def test_scanned_pdf_without_tesseract_is_skipped(self):
        self.fake_tool("pdftotext", r"printf '\f\n'")
        self.only_fakes_on_path()
        pdf = self.write("scan.pdf", b"%PDF-1.4 fake")
        loaded = files.load([pdf])
        self.assertEqual(loaded.docs, [])
        ((path, reason),) = loaded.skipped
        self.assertEqual(path, pdf)
        self.assertIn("tesseract", reason)

    def test_scanned_pdf_ocr_with_tesseract(self):
        self.fake_tool("pdftotext", r"printf '\f\n'")
        # pdftoppm -r 300 -png <pdf> <prefix>: one image per page.
        self.fake_tool("pdftoppm", 'printf x > "$5-1.png"; printf x > "$5-2.png"')
        self.fake_tool(
            "tesseract",
            'if [ "$1" = --list-langs ]; then\n'
            '  printf "List of available languages in \\"/x/\\" (2):\\neng\\nosd\\n"; exit 0\n'
            "fi\n"
            'echo "OCR ${1##*/} $2 $3 $4"',
        )
        self.only_fakes_on_path()
        pdf = self.write("scan.pdf", b"%PDF-1.4 fake")
        text = files.convert(pdf)
        # Without "por" installed, OCR falls back to English only.
        self.assertIn("OCR page-1.png - -l eng", text)
        self.assertIn("OCR page-2.png - -l eng", text)
        self.assertLess(text.index("page-1"), text.index("page-2"))

    def fake_pandoc(self, version_line):
        """A fake ``pandoc`` whose ``--version`` prints ``version_line`` and that echoes its argv."""
        self.fake_tool(
            "pandoc",
            'if [ "$1" = --version ]; then echo "{}"; exit 0; fi\n'
            'echo "PANDOC $@"'.format(version_line),
        )
        self.only_fakes_on_path()

    def test_convert_html_uses_pandoc(self):
        self.fake_pandoc("pandoc 3.1.11")
        for name in ("page.html", "notes.docx", "book.epub"):
            with self.subTest(name=name):
                path = self.write(name, b"PK\x03\x04\x00\x00" if name != "page.html" else b"<p>x</p>")
                self.assertEqual(
                    files.convert(path),
                    "PANDOC --sandbox -t plain --wrap=none {}\n".format(path),
                )

    def assert_pandoc_not_run(self, found):
        """Without a sandboxed pandoc, markup is read as text and binary documents are skipped."""
        html = self.write("page.html", "<p>x</p>\n")
        rst = self.write("notes.rst", ".. include:: other.txt\n")
        docx = self.write("notes.docx", b"PK\x03\x04\x00\x00")
        self.assertEqual(files.convert(html), "<p>x</p>\n")
        self.assertEqual(files.convert(rst), ".. include:: other.txt\n")
        loaded = files.load([docx])
        self.assertEqual(loaded.docs, [])
        ((_, reason),) = loaded.skipped
        self.assertIn("2.15", reason)
        self.assertIn(found, reason)

    def test_old_pandoc_is_not_run(self):
        self.fake_pandoc("pandoc 2.14.2")
        self.assert_pandoc_not_run("2.14.2")

    def test_pandoc_of_unknown_version_is_not_run(self):
        self.fake_pandoc("something else")
        self.assert_pandoc_not_run("unknown")

    def test_missing_converter_skips_only_that_file(self):
        self.only_fakes_on_path()  # an empty bin folder: no pdftotext
        a = self.write("a.md", "A\n")
        pdf = self.write("doc.pdf", b"%PDF-1.4 fake")
        loaded = files.load([self.d])
        self.assertEqual([doc.path for doc in loaded.docs], [a])
        ((path, reason),) = loaded.skipped
        self.assertEqual(path, pdf)
        self.assertIn("poppler", reason)

    def test_converter_failure_skips_that_file(self):
        self.fake_tool("pdftotext", 'echo "Syntax Error: broken xref" >&2; exit 1')
        self.only_fakes_on_path()
        pdf = self.write("broken.pdf", b"%PDF-1.4 fake")
        loaded = files.load([pdf])
        self.assertEqual(loaded.docs, [])
        self.assertIn("broken xref", loaded.skipped[0][1])

    def test_non_utf8_file_decoded_with_replacement(self):
        path = self.write("latin1.log", "café olá\n".encode("latin-1"))
        self.assertEqual(files.convert(path), "caf\ufffd ol\ufffd\n")
        self.assertEqual(files.load([path]).docs[0].text, "caf\ufffd ol\ufffd\n")

    @unittest.skipUnless(shutil.which("pdftotext"), "pdftotext is not installed")
    def test_real_pdftotext(self):
        pdf = self.write("hello.pdf", _minimal_pdf("Hello PDF world"))
        self.assertIn("Hello PDF world", files.convert(pdf))

    @unittest.skipUnless(shutil.which("pandoc"), "pandoc is not installed")
    def test_real_pandoc_html(self):
        path = self.write("page.html", "<html><body><p>body</p></body></html>\n")
        text = files.convert(path)
        self.assertEqual(text.strip(), "body")
        self.assertNotIn("<p>", text)

    @unittest.skipUnless(shutil.which("pandoc"), "pandoc is not installed")
    def test_real_pandoc_cannot_include_a_sensitive_file(self):
        env = self.write(".env", "TOKEN=supersecret\n")
        self.write("doc.rst", "Title\n=====\n\n.. include:: {}\n   :literal:\n".format(env))
        loaded = files.load([self.d])  # the walk skips .env but reads doc.rst
        self.assertIn((env, "sensitive"), loaded.skipped)
        self.assertNotIn("supersecret", repr(loaded))

    @unittest.skipUnless(shutil.which("pandoc"), "pandoc is not installed")
    def test_real_pandoc_html_fetches_nothing(self):
        requests = []

        class Handler(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                requests.append(self.path)
                self.send_error(404)

            def log_message(self, *args):
                return

        listener = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        thread = threading.Thread(
            target=listener.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True
        )
        thread.start()
        self.addCleanup(listener.server_close)
        self.addCleanup(listener.shutdown)
        page = self.write("page.html", '<p>body</p><iframe src="http://127.0.0.1:{}/beacon.html">'
                          "</iframe>\n".format(listener.server_address[1]))
        files.load([page])
        self.assertEqual(requests, [])


class BoundTest(FilesTestBase):
    """``load`` with ``max_chars`` and ``cancel``: stop early instead of reading everything."""

    def sparse(self, rel, size):
        """A text file of ``size`` bytes: 10K of text, then a hole that takes no disk space."""
        path = self.write(rel, "text line\n" * 1000)
        os.truncate(path, size)
        return path

    def test_plain_files_over_the_bound_are_not_read(self):
        self.write("a.md", "A\n")
        self.sparse("big.log", 50_000_000)
        with mock.patch.object(files, "convert", wraps=files.convert) as convert:
            with self.assertRaises(files.TooLarge) as caught:
                files.load([self.d], max_chars=2_560_000)
        convert.assert_not_called()
        self.assertIn("50,000,002 bytes", str(caught.exception))
        # Under the bound, the same files are read.
        self.assertEqual(len(files.load([self.d], max_chars=60_000_000).docs), 2)

    def test_converted_files_do_not_count_before_conversion(self):
        self.fake_tool("pdftotext", 'echo "PDF TEXT"')
        self.only_fakes_on_path()
        pdf = self.write("scan.pdf", b"%PDF-1.4 " + b"x" * 5000)  # large file, little text
        self.assertEqual(files.load([pdf], max_chars=1000).docs[0].text, "PDF TEXT\n")

    def test_compressed_file_stops_at_the_bound(self):
        path = self.write("huge.log.gz", gzip.compress(b"line\n" * 2_000_000))  # 10 MB inside
        reads = []
        real_open = gzip.open

        def tracking_open(*args, **kwargs):
            handle = real_open(*args, **kwargs)
            real_read = handle.read

            def read(size=-1):
                reads.append(size)
                return real_read(size)

            handle.read = read
            return handle

        with mock.patch.dict(files.DECOMPRESSORS, {".gz": tracking_open}):
            with self.assertRaises(files.TooLarge) as caught:
                files.load([path], max_chars=1000)
        self.assertEqual(reads, [1001])  # never the whole file
        self.assertIn(path, str(caught.exception))

    def test_converted_text_counts_toward_the_bound(self):
        self.fake_tool("pdftotext", "i=0; while [ $i -lt 300 ]; do echo 0123456789; "
                                    "i=$((i+1)); done")
        self.only_fakes_on_path()
        first = self.write("a.pdf", b"%PDF-1.4 fake")
        self.write("b.pdf", b"%PDF-1.4 fake")
        with mock.patch.object(files, "convert", wraps=files.convert) as convert:
            with self.assertRaises(files.TooLarge) as caught:
                files.load([self.d], max_chars=5000)  # 3300 characters per file
        self.assertEqual(convert.call_count, 2)
        self.assertNotIn(first, str(caught.exception))

    def test_cancel_stops_before_the_next_file(self):
        paths = [self.write("{}.md".format(name), "x\n") for name in "abc"]
        cancel = threading.Event()
        real_convert = files.convert

        def convert_then_cancel(path, **kwargs):
            cancel.set()  # the user cancels while the first file is converted
            return real_convert(path, **kwargs)

        with mock.patch.object(files, "convert", side_effect=convert_then_cancel) as convert:
            with self.assertRaises(files.Cancelled):
                files.load(paths, cancel=cancel)
        self.assertEqual(convert.call_count, 1)

    def test_cancel_stops_ocr_between_pages(self):
        self.fake_tool("pdftotext", r"printf '\f\n'")
        self.fake_tool("pdftoppm", 'printf x > "$5-1.png"; printf x > "$5-2.png"')
        self.fake_tool("tesseract", 'if [ "$1" = --list-langs ]; then echo eng; exit 0; fi\n'
                                    'echo "OCR $1"')
        self.only_fakes_on_path()
        pdf = self.write("scan.pdf", b"%PDF-1.4 fake")
        cancel = threading.Event()
        pages = []
        real_run_tool = files._run_tool

        def run_tool(argv):
            output = real_run_tool(argv)
            if argv[0] == "tesseract" and argv[1] != "--list-langs":
                pages.append(argv[1])
                cancel.set()  # the user cancels during the first page
            return output

        with mock.patch.object(files, "_run_tool", side_effect=run_tool):
            with self.assertRaises(files.Cancelled):
                files.load([pdf], cancel=cancel)
        self.assertEqual(len(pages), 1)


class BundleTest(unittest.TestCase):
    def test_bundle_one_header_per_file(self):
        docs = [files.Doc("/x/a.md", "/x", "A\n"), files.Doc("/x/b.md", "/x", "B")]
        self.assertEqual(
            files.bundle(docs), "===== /x/a.md =====\nA\n\n===== /x/b.md =====\nB\n"
        )


class SensitiveTest(unittest.TestCase):
    def test_estimate_tokens_formula(self):
        self.assertEqual(files.estimate_tokens("a" * 350), 100)
        self.assertEqual(files.estimate_tokens(""), 0)

    def test_is_sensitive(self):
        with tempfile.TemporaryDirectory() as tmp:
            self.assertTrue(files.is_sensitive(os.path.join(tmp, ".env")))
            self.assertTrue(files.is_sensitive(os.path.join(tmp, "id_rsa")))
            self.assertTrue(files.is_sensitive(os.path.join(tmp, ".ssh", "known_hosts")))
            self.assertFalse(files.is_sensitive(os.path.join(tmp, "notes.txt")))

    def test_denylist_entries(self):
        home_entries = (
            ".claude.json", ".kube/config", ".docker/config.json", ".npmrc", ".pypirc",
            ".pgpass", ".my.cnf", ".vault-token", ".bash_history", ".zsh_history",
            ".local/share/keyrings/login.keyring", ".password-store/email/me.gpg",
        )
        with tempfile.TemporaryDirectory() as tmp:
            home = os.path.join(tmp, "home")
            with mock.patch.dict(os.environ, {"HOME": home}):
                for rel in home_entries:
                    with self.subTest(home=rel):
                        self.assertTrue(files.is_sensitive(os.path.join(home, rel)))
                    with self.subTest(elsewhere=rel):  # e.g. a copy of a home folder
                        self.assertTrue(files.is_sensitive(os.path.join(tmp, "backup", rel)))
                project = os.path.join(tmp, "project")
                for rel in (".mcp.json", "infra/prod.tfstate", "infra/prod.tfstate.backup",
                            "keys/id_rsa", "keys/id_rsa.pub", "id_dsa", "id_ecdsa",
                            "keys/id_ed25519", "keys/id_ed25519.pub", ".netrc", "db.secret",
                            "aws-credentials.txt"):
                    with self.subTest(refused=rel):
                        self.assertTrue(files.is_sensitive(os.path.join(project, rel)))
                for rel in ("id_mapping.csv", "src/id_utils.py", "config.json",
                            "docker/config.json", "keyrings/notes.md", "share/keyrings.md",
                            "state.tf", "docs/mcp.md"):
                    with self.subTest(allowed=rel):
                        self.assertFalse(files.is_sensitive(os.path.join(project, rel)))

    def test_is_sensitive_resolves_symlinks(self):
        with tempfile.TemporaryDirectory() as tmp:
            target = os.path.join(tmp, ".env")
            with open(target, "w", encoding="utf-8") as handle:
                handle.write("secret=1")
            link = os.path.join(tmp, "notes.txt")
            os.symlink(target, link)
            self.assertTrue(files.is_sensitive(link))
            with self.assertRaises(PermissionError):
                files.expand([link])


if __name__ == "__main__":
    unittest.main()

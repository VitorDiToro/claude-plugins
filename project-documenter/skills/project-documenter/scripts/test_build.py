"""Tests for build.sh and the LaTeX template (engine and Graphviz diagrams)."""
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

from tests.helpers import SCRIPTS, build, has_latex, make_doc, make_markdown_doc, pdf_text, raster_images


@unittest.skipUnless(has_latex(), "no LaTeX engine installed")
class LatexBuildTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls._tmp.cleanup)
        cls.tmp = Path(cls._tmp.name)
        cls.doc = make_doc(cls.tmp / "docs" / "technical")
        cls.result = build(cls.doc)
        cls.text = pdf_text(cls.doc / "technical.pdf")

    def test_builds_pdf_and_keeps_folder_clean(self):
        self.assertEqual(self.result.returncode, 0, self.result.stderr)
        self.assertTrue((self.doc / "technical.pdf").exists())
        leftovers = [p.name for p in self.doc.iterdir() if p.suffix in {".aux", ".log", ".toc", ".out", ".xdv"}]
        self.assertEqual(leftovers, [])

    def test_accents_and_symbols_in_code_survive(self):
        self.assertIn('msg = "Não há seção"', self.text)
        self.assertIn("ação → próxima ├── árvore", self.text)

    def test_unknown_code_language_still_prints(self):
        self.assertIn('key = "value with 100% & $dollar #hash"', self.text)

    def test_special_characters_in_paths(self):
        flat = self.text.replace("\n", "")
        self.assertIn("src/my_mod/a%b#c&d.py:10-12", flat)
        self.assertIn("docs/visão geral.md:3", flat)

    def test_reference_without_lines_prints_only_the_path(self):
        self.assertIn("lives in src/core and nowhere", self.text)

    def test_nothing_overflows(self):
        self.assertNotIn("WARNING overfull", self.result.stdout)

    def test_clean_document_has_no_warnings(self):
        self.assertNotIn("WARNING", self.result.stdout)

    def test_dot_becomes_vector_pdf(self):
        self.assertTrue((self.doc / "diagrams/flow.pdf").exists())
        self.assertEqual(raster_images(self.doc / "diagrams/flow.pdf"), 0)
        self.assertIn("Database", self.text)

    def test_sequence_diagram_shows_participants_and_messages(self):
        for label in ("API server", "POST /login", "validate the token", "200 OK"):
            self.assertIn(label, self.text)

    def test_text_fills_the_page_before_a_figure_that_does_not_fit(self):
        filler = "\n\n".join(f"Paragraph {n} of the filler text." for n in range(26))
        section = f"\\clearpage\n\\section{{Float}}\n{filler}\n\n\\diagram{{tall}}{{Tall}}\n\nText after the figure.\n\n" \
                  "\\begin{concept}{With an image}\n\\image{pixel.png}{In a box}\n\\end{concept}\n"
        doc = make_doc(self.tmp / "float", {"99-float.tex": section})
        (doc / "diagrams/tall.dot").write_text("digraph { a -> b -> c -> d -> e -> f }")
        self.assertEqual(build(doc).returncode, 0)
        page = next(p for p in pdf_text(doc / "technical.pdf").split("\f") if "Paragraph 25" in p)
        self.assertIn("Text after the figure.", page)

    def test_heading_stays_with_its_table(self):
        section = "\\section{Tables}\n"
        for n, space in enumerate(("21.2", "21.8", "22.4", "23.0")):
            section += (f"\\clearpage\\vspace*{{{space}cm}}\n\\subsection{{Heading {n}}}\n\\begin{{longtable}}{{ll}}\n\\toprule\n"
                        f"A & B \\\\\n\\midrule\n\\endhead\nCell {n} & x \\\\\nMore & y \\\\\n\\bottomrule\n\\end{{longtable}}\n")
        doc = make_doc(self.tmp / "tables", {"99-tables.tex": section})
        self.assertEqual(build(doc).returncode, 0)
        pages = pdf_text(doc / "technical.pdf").split("\f")[3:]
        for n in range(4):
            self.assertTrue(any(f"Heading {n}" in p and f"Cell {n}" in p for p in pages), f"heading {n} is alone")

    def test_every_character_of_the_code_font_prints_in_order(self):
        words = ["CO₂_LIMIT", "București", "(a∧b)", "ещё", "Việt_Nam", "x⁻¹", "½", "ﬁn", "λ→∀x"]
        code = "".join(f"\\begin{{codeblock}}{{python}}{{a.py}}{{1}}\nv = '{w}'  # {w}\n\\end{{codeblock}}\n" for w in words)
        doc = make_doc(self.tmp / "order", {"98-order.tex": "\\section{Order}\n" + code})
        self.assertNotIn("missing-character", build(doc).stdout)
        text = pdf_text(doc / "technical.pdf").replace("fi", "ﬁ")
        for w in words:
            self.assertIn(f"v = '{w}' # {w}", " ".join(text.split()), w)

    def test_long_tokens_in_code_stay_inside_the_margin(self):
        hexa, digits, name = "3f9ac07e" * 16, "4096" * 40, "very_long_name_of_a_function" * 5
        key = "MIIEpAIBAAKCAQEA7b+Qx/" * 7
        lines = [hexa, digits, name, f"key = '{key}'", f"# {hexa}", f"x = {hexa}  # {key}"]
        code = "\\begin{codeblock}{python}{a.py}{1-6}\n" + "\n".join(lines) + "\n\\end{codeblock}\n"
        doc = make_doc(self.tmp / "tokens", {"97-tokens.tex": "\\section{Tokens}\n" + code})
        self.assertNotIn("WARNING overfull", build(doc).stdout)
        text = "".join(pdf_text(doc / "technical.pdf").split()).replace(",→", "")   # the mark of a continued line
        for token in (hexa, digits, name, key):
            self.assertIn(token, text)

    def test_missing_glyph_is_reported(self):
        doc = make_doc(self.tmp / "emoji", {"02-emoji.tex":
            "\\section{Emoji}\n\\begin{codeblock}{python}{a.py}{1}\nprint('\U0001F680')\n\\end{codeblock}\n"})
        self.assertIn("WARNING missing-character", build(doc).stdout)

    def test_overflow_names_the_section(self):
        doc = make_doc(self.tmp / "wide", {"02-wide.tex": "\\section{Wide}\n\\noindent\\rule{30cm}{1pt}\n"})
        out = build(doc).stdout
        self.assertRegex(out, r"WARNING overfull .*sections/02-wide\.tex")

    def test_latex_error_returns_1_and_shows_message(self):
        doc = make_doc(self.tmp / "broken", {"02-broken.tex": "\\section{Broken}\n\\undefinedmacro\n"})
        (doc / "technical.pdf").write_bytes(b"%PDF old")
        r = build(doc)
        self.assertEqual(r.returncode, 1)
        self.assertIn("undefinedmacro", r.stderr)
        self.assertIn("earlier build", r.stderr)


class BuildWithoutLatexTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.tmp = Path(self._tmp.name)

    def test_no_engine_returns_3(self):
        doc = make_doc(self.tmp / "d")
        self.assertEqual(build(doc, DOC_ENGINE="none").returncode, 3)

    def test_broken_dot_returns_2_and_names_it(self):
        doc = make_markdown_doc(self.tmp / "d")
        (doc / "diagrams/bad.dot").write_text("digraph { a -> ")
        r = build(doc)
        self.assertEqual(r.returncode, 2)
        self.assertIn("bad.dot", r.stderr)

    def test_markdown_exports_svg_only(self):
        doc = make_markdown_doc(self.tmp / "d")
        r = build(doc, DOC_ENGINE="none")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertTrue((doc / "diagrams/flow.svg").exists())
        self.assertEqual(list(doc.rglob("*.pdf")), [])


class CheckTest(unittest.TestCase):
    """build.sh --check says which tools are missing, before anything is written."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.home = Path(self._tmp.name)
        self.bin = self.home / "bin"
        self.bin.mkdir()
        for tool in ("bash", "dirname"):
            (self.bin / tool).symlink_to(shutil.which(tool))

    def tool(self, path):
        path = self.home / path
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("#!/bin/sh\n")
        path.chmod(0o755)

    def check(self, *args):
        return subprocess.run([shutil.which("bash"), str(SCRIPTS / "build.sh"), "--check", *args], capture_output=True, text=True,
                              env={"PATH": str(self.bin), "HOME": str(self.home)})

    def test_names_every_missing_tool(self):
        r = self.check("latex")
        self.assertEqual(r.returncode, 1)
        self.assertIn("missing graphviz", r.stdout)
        self.assertIn("missing latex", r.stdout)
        self.assertNotIn("missing latex", self.check("markdown").stdout)
        r = self.check("markdown", "drawio")
        self.assertIn("missing drawio-export", r.stdout)
        self.assertIn("missing poppler", r.stdout)

    def test_latexmk_without_xelatex_is_not_enough(self):
        self.tool("bin/dot")
        self.tool("bin/latexmk")
        self.assertEqual(self.check("latex").returncode, 1)
        self.tool("bin/xelatex")
        r = self.check("latex")
        self.assertEqual((r.returncode, r.stdout), (0, "ok\n"))

    def test_tectonic_outside_the_path_is_found(self):
        self.tool("bin/dot")
        self.tool(".local/bin/tectonic")
        self.assertEqual(self.check("latex").returncode, 0)


if __name__ == "__main__":
    unittest.main()

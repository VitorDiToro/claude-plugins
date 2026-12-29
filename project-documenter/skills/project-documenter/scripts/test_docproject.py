"""Tests for docproject.py: document folder, manifest and hash-based status."""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from datetime import date
from pathlib import Path

from tests.helpers import SCRIPTS

SCRIPT = SCRIPTS / "docproject.py"
GIT = ["git", "-c", "user.name=t", "-c", "user.email=t@example.com"]


class ProjectCase(unittest.TestCase):
    """A small repository with a two-section technical document already generated."""
    markdown = False

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.repo = Path(self._tmp.name) / "repo"
        self.out = self.repo / "docs/project-docs" / ("technical-md" if self.markdown else "technical")
        self.write("src/app.py", "one\ntwo\nthree\n")
        self.write("src/db.py", "one\ntwo\n")
        self.write("README.md", "readme\n")
        subprocess.run([*GIT, "init", "-q", "."], cwd=self.repo, check=True)
        self.commit()

    def write(self, rel, text):
        p = self.repo / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8")
        return p

    def commit(self):
        subprocess.run(["git", "add", "-A"], cwd=self.repo, check=True)
        subprocess.run([*GIT, "commit", "-q", "-m", "x", "--allow-empty"], cwd=self.repo, check=True)

    def run_cli(self, command, *args):
        return subprocess.run([sys.executable, str(SCRIPT), command, "--repo", str(self.repo), "--out", str(self.out),
                               *args], capture_output=True, text=True)

    def ok(self, command, *args):
        r = self.run_cli(command, *args)
        self.assertEqual(r.returncode, 0, r.stderr)
        return r.stdout

    def init(self, *args):
        fmt = ["--format", "markdown"] if self.markdown else []
        return self.ok("init", "--profile", "technical", "--language", "en", "--title", "My_App & co",
                       "--subtitle", "Technical documentation", *fmt, *args)

    def section(self, name, text):
        return self.write(self.out.relative_to(self.repo) / "sections" / name, text)

    def output(self, rel, text="x"):
        return self.write(self.out.relative_to(self.repo) / rel, text)

    def generate(self):
        """01-intro is about app.py and has a diagram; 02-data is about db.py."""
        self.init()
        self.output("diagrams/flow.dot", "digraph { a -> b }")
        self.output("diagrams/flow.drawio", "<mxfile/>")
        self.section("01-intro.tex", "\\section{Intro}\nSee \\src{src/app.py}{1-2}.\n\\diagram{flow}{Flow}\n")
        self.section("02-data.tex", "\\section{Data}\nSee \\src{src/db.py}{1}.\n")
        self.ok("record", "--section", "01-intro")
        self.ok("record", "--section", "02-data")
        self.ok("finish")
        self.touch_pdf()

    def touch_pdf(self):
        pdf = self.out / "technical.pdf"
        pdf.write_bytes(b"%PDF")
        os.utime(pdf, (time.time() + 5, time.time() + 5))

    def status(self, *args):
        return json.loads(self.ok("status", *args))

    def manifest(self):
        return json.loads((self.out / "manifest.json").read_text(encoding="utf-8"))


class StatusTest(ProjectCase):
    def setUp(self):
        super().setUp()
        self.generate()

    def actions(self):
        return {k: v["action"] for k, v in self.status()["sections"].items()}

    def test_nothing_changed_is_up_to_date(self):
        s = self.status()
        self.assertTrue(s["up_to_date"], s)
        self.assertEqual(self.actions(), {"01-intro": "skip", "02-data": "skip"})

    def test_user_edit_with_same_sources_is_verify(self):
        self.section("02-data.tex", "\\section{Data}\nMy own words.\n")
        s = self.status()
        self.assertEqual(s["sections"]["02-data"]["action"], "verify")
        self.assertEqual(s["sections"]["02-data"]["edited_outputs"], ["sections/02-data.tex"])
        self.assertEqual(s["sections"]["01-intro"]["action"], "skip")

    def test_changed_source_is_update_only_for_its_sections(self):
        self.write("src/db.py", "changed\n")
        s = self.status()
        self.assertFalse(s["up_to_date"])
        self.assertEqual(self.actions(), {"01-intro": "skip", "02-data": "update"})
        self.assertEqual(s["sections"]["02-data"]["changed_sources"], ["src/db.py"])
        self.assertEqual(s["unassigned"]["changed"], [])

    def test_changed_source_and_edited_tex_is_backup_then_update(self):
        self.write("src/db.py", "changed\n")
        self.section("02-data.tex", "\\section{Data}\nMy own words.\n")
        self.assertEqual(self.actions()["02-data"], "backup_then_update")

    def test_edited_diagram_goes_to_keep_diagrams(self):
        self.write("src/app.py", "changed\n")
        self.output("diagrams/flow.drawio", "<mxfile>mine</mxfile>")
        s = self.status()["sections"]["01-intro"]
        self.assertEqual(s["action"], "update")
        self.assertEqual(s["keep_diagrams"], ["diagrams/flow.drawio"])

    def test_kept_flag_survives_two_generations(self):
        self.output("diagrams/flow.drawio", "<mxfile>mine</mxfile>")
        self.ok("record", "--section", "01-intro", "--kept", "diagrams/flow.drawio")
        self.assertEqual(self.actions()["01-intro"], "skip")
        self.ok("record", "--section", "01-intro")
        self.write("src/app.py", "changed\n")
        self.assertEqual(self.status()["sections"]["01-intro"]["keep_diagrams"], ["diagrams/flow.drawio"])
        self.output("diagrams/flow.drawio", "<mxfile>new</mxfile>")
        self.ok("record", "--section", "01-intro", "--rewritten", "diagrams/flow.drawio")
        self.write("src/app.py", "changed again\n")
        self.assertEqual(self.status()["sections"]["01-intro"]["keep_diagrams"], [])

    def test_kept_text_is_backed_up_when_its_sources_change_later(self):
        self.section("02-data.tex", "\\section{Data}\nMine. \\src{src/db.py}{1}\n")
        self.ok("record", "--section", "02-data", "--kept", "sections/02-data.tex")
        self.write("src/db.py", "changed\n")
        self.assertEqual(self.actions()["02-data"], "backup_then_update")

    def test_record_refuses_changed_output_without_rewritten_or_kept(self):
        self.output("diagrams/flow.drawio", "<mxfile>mine</mxfile>")
        r = self.run_cli("record", "--section", "01-intro")
        self.assertEqual(r.returncode, 1)
        self.assertIn("diagrams/flow.drawio", r.stderr)

    def test_new_file_is_unassigned_and_not_up_to_date(self):
        self.write("src/billing.py", "new\n")
        s = self.status()
        self.assertEqual(s["unassigned"]["new"], ["src/billing.py"])
        self.assertFalse(s["up_to_date"])

    def test_changed_and_removed_files_no_section_uses(self):
        (self.repo / "README.md").unlink()
        self.assertEqual(self.status()["unassigned"]["removed"], ["README.md"])
        self.write("README.md", "other\n")
        self.assertEqual(self.status()["unassigned"]["changed"], ["README.md"])

    def test_removed_source_is_a_changed_source(self):
        (self.repo / "src/db.py").unlink()
        s = self.status()["sections"]["02-data"]
        self.assertEqual((s["action"], s["changed_sources"]), ("update", ["src/db.py"]))

    def test_changed_source_lists_stale_screenshots(self):
        self.output("images/home.png")
        self.section("02-data.tex", "\\section{Data}\n\\src{src/db.py}{1}\n\\image{home.png}{Home}\n")
        self.ok("record", "--section", "02-data", "--rewritten", "sections/02-data.tex", "--screenshots", "images/home.png")
        self.assertEqual(self.status()["sections"]["02-data"]["stale_screenshots"], [])
        self.write("src/db.py", "changed\n")
        self.assertEqual(self.status()["sections"]["02-data"]["stale_screenshots"], ["images/home.png"])

    def test_language_change_sets_flag(self):
        self.assertFalse(self.status("--language", "en")["language_changed"])
        s = self.status("--language", "pt-BR")
        self.assertTrue(s["language_changed"])
        self.assertFalse(s["up_to_date"])

    def test_deleted_output_is_reported(self):
        (self.out / "diagrams/flow.drawio").unlink()
        s = self.status()["sections"]["01-intro"]
        self.assertEqual((s["action"], s["missing_outputs"]), ("update", ["diagrams/flow.drawio"]))
        (self.out / "sections/02-data.tex").unlink()
        self.assertEqual(self.status()["sections"]["02-data"]["missing_outputs"], ["sections/02-data.tex"])

    def test_unverified_section_of_claude_is_checked_again(self):
        self.ok("record", "--section", "02-data", "--unverified")
        self.assertEqual(self.actions()["02-data"], "recheck")

    def test_unverified_section_of_the_user_is_verify(self):
        self.section("02-data.tex", "\\section{Data}\nMy own words.\n")
        self.ok("record", "--section", "02-data", "--kept", "sections/02-data.tex", "--unverified")
        self.assertEqual(self.actions()["02-data"], "verify")

    def test_pdf_missing_or_older_than_text(self):
        old = time.time() - 100
        os.utime(self.out / "technical.pdf", (old, old))
        self.assertEqual(self.status()["build"], "stale")
        (self.out / "technical.pdf").unlink()
        s = self.status()
        self.assertEqual((s["build"], s["up_to_date"]), ("missing", False))

    def test_status_changes_nothing(self):
        before = {p: p.read_bytes() for p in self.out.rglob("*") if p.is_file()}
        self.status()
        self.assertEqual(before, {p: p.read_bytes() for p in self.out.rglob("*") if p.is_file()})


class RecordAndFinishTest(ProjectCase):
    def test_init_fills_the_template(self):
        self.init()
        tex = (self.out / "technical.tex").read_text()
        self.assertIn(r"\newcommand{\doctitle}{My\_App \& co}", tex)
        self.assertNotIn("@@", tex)
        self.assertTrue((self.out / "projectdoc.sty").exists() and (self.out / "build.sh").exists())
        self.assertEqual(self.run_cli("init", "--profile", "technical", "--language", "en", "--title", "x",
                                      "--subtitle", "y").returncode, 1)

    def test_init_replace_keeps_the_old_document(self):
        self.generate()
        self.init("--replace")
        self.assertEqual(self.manifest()["sections"], {})
        self.assertEqual(list((self.out / "sections").iterdir()), [])
        old = self.out / "previous" / date.today().isoformat()
        self.assertTrue((old / "sections/01-intro.tex").exists() and (old / "diagrams/flow.drawio").exists())

    def test_language_sets_hyphenation_and_unknown_warns(self):
        r = self.run_cli("init", "--profile", "technical", "--language", "pt-BR", "--title", "x", "--subtitle", "y")
        self.assertIn("[brazilian,", (self.out / "technical.tex").read_text())
        self.assertEqual(r.stderr, "")
        r = self.run_cli("init", "--replace", "--profile", "technical", "--language", "tlh", "--title", "x", "--subtitle", "y")
        self.assertEqual(r.returncode, 0)
        self.assertIn("tlh", r.stderr)

    def test_sources_stay_when_record_does_not_name_them(self):
        self.init()
        self.section("01-intro.tex", "\\section{I}\nSee \\src{src/app.py}{1}.\n")
        self.ok("record", "--section", "01-intro", "--sources", "README.md", "src/db.py", "--unverified")
        (self.repo / "src/db.py").unlink()
        self.ok("record", "--section", "01-intro", "--compared")
        self.assertEqual(sorted(self.manifest()["sections"]["01-intro"]["sources"]), ["README.md", "src/app.py"])
        self.ok("record", "--section", "01-intro", "--sources", "src/app.py")
        self.assertEqual(sorted(self.manifest()["sections"]["01-intro"]["sources"]), ["src/app.py"])

    def test_cited_files_are_added_to_sources(self):
        self.init()
        self.section("01-intro.tex", "\\section{A}\n\\src{src/app.py}{1} and \\src{src}{}\n"
                                     "\\begin{codeblock}{python}{src/db.py}{1}\none\n\\end{codeblock}\n")
        self.ok("record", "--section", "01-intro", "--sources", "README.md")
        self.assertEqual(sorted(self.manifest()["sections"]["01-intro"]["sources"]), ["README.md", "src/app.py", "src/db.py"])

    def test_record_unknown_source_fails(self):
        self.init()
        self.section("01-intro.tex", "\\section{A}\n")
        r = self.run_cli("record", "--section", "01-intro", "--sources", "nope.py")
        self.assertEqual(r.returncode, 1)
        self.assertIn("nope.py", r.stderr)

    def test_main_file_lists_sections_in_order_with_date_and_commit(self):
        self.init()
        for name in ("02-b.tex", "01-a.tex"):
            self.section(name, "\\section{X}\n")
            self.ok("record", "--section", name[:-4])
        self.ok("finish")
        tex = (self.out / "technical.tex").read_text()
        self.assertLess(tex.index(r"\input{sections/01-a.tex}"), tex.index(r"\input{sections/02-b.tex}"))
        self.assertIn(r"\newcommand{\docdate}{" + date.today().isoformat() + "}", tex)
        commit = subprocess.run(["git", "rev-parse", "--short", "HEAD"], cwd=self.repo, capture_output=True, text=True).stdout.strip()
        self.assertIn(r"\newcommand{\doccommit}{" + commit + "}", tex)

    def test_uncommitted_changes_are_marked(self):
        self.init()
        self.section("01-a.tex", "\\section{X}\n")
        self.ok("record", "--section", "01-a")
        self.write("src/app.py", "not committed\n")
        self.ok("finish")
        self.assertTrue(self.manifest()["commit"].endswith("-dirty"))

    def test_finish_refuses_unrecorded_or_changed_sections(self):
        self.init()
        self.section("01-a.tex", "\\section{X}\n")
        r = self.run_cli("finish")
        self.assertEqual(r.returncode, 1)
        self.assertIn("01-a", r.stderr)
        self.ok("record", "--section", "01-a")
        self.section("01-a.tex", "\\section{Y}\n")
        self.assertEqual(self.run_cli("finish").returncode, 1)

    def test_finish_refuses_unverified_sections(self):
        self.init()
        self.section("01-a.tex", "\\section{A}\n")
        self.ok("record", "--section", "01-a", "--unverified")
        r = self.run_cli("finish")
        self.assertEqual(r.returncode, 1)
        self.assertIn("01-a", r.stderr)
        self.ok("finish", "--allow-unverified")
        self.assertTrue(self.status()["complete"])

    def test_init_refuses_a_second_document_while_the_first_is_open(self):
        self.init()
        self.section("01-a.tex", "\\section{A}\n")
        self.ok("record", "--section", "01-a")
        overview = ["init", "--repo", str(self.repo), "--out", str(self.out.parent / "overview"), "--profile", "overview",
                    "--language", "en", "--title", "T", "--subtitle", "S"]

        def init_overview(*extra):
            return subprocess.run([sys.executable, str(SCRIPT), *overview, *extra], capture_output=True, text=True)
        r = init_overview()
        self.assertEqual(r.returncode, 1)
        self.assertIn("docs/project-docs/technical", r.stderr)
        self.assertFalse((self.out.parent / "overview").exists())
        self.ok("finish")
        self.assertEqual(init_overview().returncode, 0)
        self.assertEqual(init_overview("--replace").returncode, 0)

    def test_init_can_leave_an_abandoned_document_open(self):
        self.init()
        self.out = self.out.parent / "overview"
        self.init("--ignore-unfinished")

    def test_interrupted_run_is_not_up_to_date(self):
        self.init()
        self.section("01-a.tex", "\\section{X}\n")
        self.ok("record", "--section", "01-a")
        self.section("02-b.tex", "\\section{Y}\n")
        self.touch_pdf()
        s = self.status()
        self.assertEqual((s["complete"], s["up_to_date"]), (False, False))
        self.assertEqual(s["unrecorded_sections"], ["02-b"])
        self.assertEqual(s["sections"]["01-a"]["action"], "skip")

    def test_drop_removes_section_but_keeps_a_copy(self):
        self.generate()
        self.ok("drop", "--section", "01-intro")
        self.assertNotIn("01-intro", (self.out / "technical.tex").read_text())
        self.assertFalse((self.out / "sections/01-intro.tex").exists())
        self.assertFalse((self.out / "diagrams/flow.dot").exists())
        self.assertTrue((self.out / "previous" / date.today().isoformat() / "sections/01-intro.tex").exists())

    def test_backup_twice_same_day_keeps_both(self):
        self.generate()
        self.ok("backup", "sections/02-data.tex")
        self.section("02-data.tex", "second")
        self.ok("backup", "sections/02-data.tex")
        day = date.today().isoformat()
        self.assertIn("Data", (self.out / "previous" / day / "sections/02-data.tex").read_text())
        self.assertEqual((self.out / "previous" / f"{day}-2" / "sections/02-data.tex").read_text(), "second")


class HonestStatusTest(ProjectCase):
    """The status never says "up to date" about code that nobody compared with the text."""

    def status(self):
        return json.loads(self.ok("status"))

    def test_finish_refuses_project_changes_that_no_section_covers(self):
        self.generate()
        self.write("src/billing.py", "new\n")
        r = self.run_cli("finish")
        self.assertEqual(r.returncode, 1)
        self.assertIn("src/billing.py", r.stderr)
        self.assertEqual(self.status()["unassigned"]["new"], ["src/billing.py"])
        self.ok("finish", "--accept-unassigned")
        self.assertEqual(self.status()["unassigned"]["new"], [])

    def test_record_keeps_a_changed_source_as_changed(self):
        self.generate()
        self.write("src/app.py", "one\nTWO\nthree\n")
        self.assertIn("src/app.py", self.ok("record", "--section", "01-intro"))
        self.assertEqual(self.status()["sections"]["01-intro"]["changed_sources"], ["src/app.py"])
        r = self.run_cli("finish")
        self.assertEqual(r.returncode, 1)
        self.assertIn("01-intro", r.stderr)
        self.ok("record", "--section", "01-intro", "--compared")
        self.assertEqual(self.status()["sections"]["01-intro"]["action"], "skip")
        self.ok("finish")

    def test_record_keeps_a_deleted_source_as_changed(self):
        self.init()
        self.section("01-intro.tex", "\\section{Intro}\nText.\n")
        self.ok("record", "--section", "01-intro", "--sources", "src/db.py")
        (self.repo / "src/db.py").unlink()
        self.ok("record", "--section", "01-intro")
        self.assertEqual(self.status()["sections"]["01-intro"]["changed_sources"], ["src/db.py"])
        self.ok("record", "--section", "01-intro", "--compared")
        self.assertEqual(self.status()["sections"]["01-intro"]["changed_sources"], [])

    def test_folder_ignored_by_an_outer_repository(self):
        self.generate()
        shutil.rmtree(self.repo / ".git")
        outer = self.repo.parent
        subprocess.run([*GIT, "init", "-q", "."], cwd=outer, check=True)
        (outer / ".gitignore").write_text("repo/\n")
        self.ok("finish", "--accept-unassigned")
        self.write("src/billing.py", "new\n")
        self.assertEqual(self.status()["unassigned"]["new"], ["src/billing.py"])

    def test_no_git_program(self):
        self.generate()
        r = subprocess.run([sys.executable, str(SCRIPT), "status", "--repo", str(self.repo), "--out", str(self.out)],
                           capture_output=True, text=True, env={**os.environ, "PATH": "/nonexistent"})
        self.assertEqual(r.returncode, 0, r.stderr)


class UserFilesTest(ProjectCase):
    """Files that the user made or edited are never lost."""

    def status(self):
        return json.loads(self.ok("status"))

    def test_backup_lists_every_file_of_the_user(self):
        self.generate()
        self.section("01-intro.tex", "\\section{Intro}\nMy words. \\src{src/app.py}{1-2}\n\\diagram{flow}{Flow}\n")
        self.ok("record", "--section", "01-intro", "--kept", "sections/01-intro.tex")
        self.output("diagrams/flow.drawio", "<mxfile>mine</mxfile>")
        self.write("src/app.py", "changed\n")
        section = self.status()["sections"]["01-intro"]
        self.assertEqual(section["action"], "backup_then_update")
        self.assertEqual(section["backup"], ["diagrams/flow.drawio", "sections/01-intro.tex"])
        self.assertEqual(self.status()["sections"]["02-data"]["backup"], [])

    def test_drawio_added_by_hand_belongs_to_the_user(self):
        self.generate()
        self.output("diagrams/links.dot", "digraph { a -> b }")
        self.section("02-data.tex", "\\section{Data}\nSee \\src{src/db.py}{1}.\n\\diagram{links}{Links}\n")
        self.ok("record", "--section", "02-data", "--rewritten", "sections/02-data.tex", "diagrams/links.dot")
        self.output("diagrams/links.drawio", "<mxfile>mine</mxfile>")
        status = self.status()
        self.assertFalse(status["up_to_date"])
        self.assertEqual(status["sections"]["02-data"]["action"], "verify")
        self.assertEqual(status["sections"]["02-data"]["edited_outputs"], ["diagrams/links.drawio"])
        self.assertEqual(status["sections"]["02-data"]["keep_diagrams"], ["diagrams/links.drawio"])
        r = self.run_cli("record", "--section", "02-data")
        self.assertEqual(r.returncode, 1)
        self.assertIn("diagrams/links.drawio", r.stderr)
        self.assertEqual(self.run_cli("finish").returncode, 1)
        self.ok("record", "--section", "02-data", "--kept", "diagrams/links.drawio")
        self.assertEqual(self.status()["sections"]["02-data"]["keep_diagrams"], ["diagrams/links.drawio"])

    def test_backup_accepts_an_absolute_path_and_refuses_one_outside(self):
        self.generate()
        r = subprocess.run([sys.executable, str(SCRIPT), "backup", "--repo", str(self.repo), "--out", str(self.out),
                            str(self.out / "sections/01-intro.tex")], capture_output=True, text=True, timeout=20)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertTrue((Path(r.stdout.strip()) / "sections/01-intro.tex").is_file())
        for outside in ("../../../README.md", str(self.repo / "README.md")):
            r = self.run_cli("backup", outside)
            self.assertEqual(r.returncode, 1)
            self.assertIn("README.md", r.stderr)


class DamagedFilesTest(ProjectCase):
    def test_file_name_that_is_not_utf8(self):
        self.generate()
        with open(os.path.join(os.fsencode(self.repo), b"caf\xe9.txt"), "w") as f:
            f.write("x")
        self.assertEqual(len(json.loads(self.ok("status"))["unassigned"]["new"]), 1)
        self.ok("finish", "--accept-unassigned")
        self.assertEqual(json.loads(self.ok("status"))["unassigned"]["new"], [])

    def test_damaged_manifest_is_a_clear_error_and_replace_works(self):
        self.generate()
        for damage in ("", "<<<<<<< HEAD\n{}\n", "[]"):
            self.output("manifest.json", damage)
            r = self.run_cli("status")
            self.assertEqual(r.returncode, 1, damage)
            self.assertIn("manifest.json is damaged", r.stderr)
            self.assertNotIn("Traceback", r.stderr)
        self.init("--replace")
        self.assertTrue(list((self.out / "previous").glob("*/sections/01-intro.tex")))
        self.assertTrue(list((self.out / "previous").glob("*/technical.tex")))

    def test_missing_main_file_is_a_clear_error(self):
        self.generate()
        (self.out / "technical.tex").unlink()
        for command in (["status"], ["record", "--section", "01-intro"], ["finish"]):
            r = self.run_cli(*command)
            self.assertEqual(r.returncode, 1)
            self.assertIn("technical.tex does not exist", r.stderr)
            self.assertNotIn("Traceback", r.stderr)


class ListingTest(ProjectCase):
    def listed(self):
        self.init()
        self.section("01-a.tex", "\\section{X}\n")
        self.ok("record", "--section", "01-a")
        self.ok("finish")
        return set(self.manifest()["project_files"])

    def test_ignored_and_output_files_are_not_listed(self):
        self.write(".gitignore", "secret.txt\n")
        self.write("secret.txt", "x")
        self.write("untracked.py", "x")
        self.assertEqual(self.listed(), {".gitignore", "README.md", "src/app.py", "src/db.py", "untracked.py"})

    def test_secret_files_are_not_listed(self):
        for name in (".env", ".env.local", "deploy/id_ed25519", "tls/key.pem", ".env.example"):
            self.write(name, "x")
        files = self.listed()
        self.assertIn(".env.example", files)
        self.assertFalse(files & {".env", ".env.local", "deploy/id_ed25519", "tls/key.pem"})

    def test_repo_without_git(self):
        shutil.rmtree(self.repo / ".git")
        for d in ("node_modules", ".venv", "__pycache__", "dist", "build"):
            self.write(f"{d}/x.js", "x")
        self.assertEqual(self.listed(), {"README.md", "src/app.py", "src/db.py"})
        self.assertEqual(self.manifest()["commit"], "")

    def test_names_with_space_and_accent(self):
        self.write("docs/visão geral.md", "x\n")
        self.init()
        self.section("01-a.tex", "\\section{X}\n\\src{docs/visão geral.md}{1}\n")
        self.ok("record", "--section", "01-a")
        self.ok("finish")
        self.touch_pdf()
        self.assertTrue(self.status()["up_to_date"])
        self.write("docs/visão geral.md", "y\n")
        self.assertEqual(self.status()["sections"]["01-a"]["changed_sources"], ["docs/visão geral.md"])

    def test_git_add_stages_only_allowed_files(self):
        self.generate()
        self.output("images/logo.png")
        self.output("diagrams/flow.pdf")
        self.output(".build/technical.log")
        self.ok("backup")
        subprocess.run(["git", "add", "docs/project-docs"], cwd=self.repo, check=True)
        staged = subprocess.run(["git", "diff", "--cached", "--name-only", "--relative=docs/project-docs"], cwd=self.repo,
                                capture_output=True, text=True).stdout.split()
        self.assertEqual(set(staged), {
            ".gitignore", "technical/technical.tex", "technical/projectdoc.sty", "technical/build.sh",
            "technical/manifest.json", "technical/sections/01-intro.tex", "technical/sections/02-data.tex",
            "technical/diagrams/flow.dot", "technical/diagrams/flow.drawio", "technical/images/logo.png"})


class MarkdownTest(ProjectCase):
    markdown = True

    def setUp(self):
        super().setUp()
        self.init()
        self.output("diagrams/flow.dot", "digraph { a -> b }")
        self.section("01-intro.md", "# The intro\n\nSee [src/app.py:1-2](../../../../src/app.py#L1-L2).\n\n"
                                    "![Flow](../diagrams/flow.svg)\n\n"
                                    "Source: [src/db.py:1](../../../../src/db.py#L1)\n\n```python\none\n```\n")
        self.ok("record", "--section", "01-intro")
        self.ok("finish")

    def test_markdown_init_record_and_index(self):
        self.assertEqual([p for p in self.out.rglob("*") if p.suffix in {".tex", ".sty", ".pdf"}], [])
        index = (self.out / "technical.md").read_text()
        self.assertIn("# My_App & co", index)
        self.assertIn("[The intro](sections/01-intro.md)", index)
        self.assertIn(date.today().isoformat(), index)
        record = self.manifest()["sections"]["01-intro"]
        self.assertEqual(sorted(record["sources"]), ["src/app.py", "src/db.py"])
        self.assertIn("diagrams/flow.dot", record["outputs"])

    def test_markdown_index_survives_missing_sections(self):
        for n in ("02-data", "03-more"):
            self.section(f"{n}.md", f"# Title {n[:2]}\n\nText.\n")
            self.ok("record", "--section", n)
        (self.out / "sections/02-data.md").unlink()
        (self.out / "sections/03-more.md").unlink()
        self.ok("record", "--section", "01-intro")
        self.ok("drop", "--section", "02-data")
        index = (self.out / "technical.md").read_text()
        self.assertIn("The intro", index)
        self.assertNotIn("02-data", index)

    def test_markdown_missing_svg_is_build_missing(self):
        self.assertEqual(self.status()["build"], "missing")
        svg = self.output("diagrams/flow.svg")
        os.utime(svg, (time.time() + 5, time.time() + 5))
        s = self.status()
        self.assertEqual((s["build"], s["up_to_date"]), ("ok", True))


if __name__ == "__main__":
    unittest.main()

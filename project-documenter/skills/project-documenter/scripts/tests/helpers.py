"""Shared helpers for the script tests."""
import os
import shutil
import subprocess
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parent.parent
ASSETS = SCRIPTS.parent / "assets"
FIXTURE = Path(__file__).resolve().parent / "fixtures" / "doc"
LOCAL_TECTONIC = Path.home() / ".local/bin/tectonic"


def has_latex():
    return bool(shutil.which("tectonic") or LOCAL_TECTONIC.exists()
                or (shutil.which("latexmk") and shutil.which("xelatex")))


def make_doc(dest, extra_sections=None):
    """Copy the fixture document to dest and create its main file from the template."""
    dest = Path(dest)
    shutil.copytree(FIXTURE, dest)
    for name, text in (extra_sections or {}).items():
        (dest / "sections" / name).write_text(text, encoding="utf-8")
    inputs = "\n".join(f"\\input{{sections/{p.name}}}" for p in sorted((dest / "sections").glob("*.tex")))
    tex = (ASSETS / "template.tex").read_text(encoding="utf-8")
    tex = (tex.replace("@@TITLE@@", "Fixture").replace("@@SUBTITLE@@", "Technical documentation")
           .replace("@@BABEL@@", "english")
           .replace("% sections:begin\n", f"% sections:begin\n{inputs}\n"))
    (dest / "technical.tex").write_text(tex, encoding="utf-8")
    shutil.copy(ASSETS / "projectdoc.sty", dest)
    shutil.copy(SCRIPTS / "build.sh", dest)
    return dest


def make_markdown_doc(dest):
    dest = Path(dest)
    shutil.copytree(FIXTURE, dest)
    for p in (dest / "sections").glob("*.tex"):
        p.unlink()
    (dest / "technical.md").write_text("# Fixture\n\n- [Flow](sections/01-flow.md)\n", encoding="utf-8")
    (dest / "sections/01-flow.md").write_text("# Flow\n\n![Flow](../diagrams/flow.svg)\n", encoding="utf-8")
    shutil.copy(SCRIPTS / "build.sh", dest)
    return dest


def build(doc, **env):
    return subprocess.run(["bash", str(Path(doc) / "build.sh")], env={**os.environ, **env},
                          capture_output=True, text=True)


def pdf_text(pdf):
    return subprocess.run(["pdftotext", "-layout", str(pdf), "-"], capture_output=True, text=True).stdout


def raster_images(pdf):
    out = subprocess.run(["pdfimages", "-list", str(pdf)], capture_output=True, text=True).stdout
    return len(out.splitlines()[2:])

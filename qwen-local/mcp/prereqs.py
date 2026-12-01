"""Command-line programs the plugin relies on, and how to install them.

Standard library only. :data:`PREREQS` lists each program with its Arch and
Debian/Ubuntu package and how much the plugin needs it:

- ``required``: a tool cannot work without it;
- ``recommended``: needed for a common kind of input (PDF, docx, man pages);
- ``optional``: needed only for a rare, slow case (scanned PDFs);
- ``suggested``: not used by the plugin, but helps narrow a command's output
  before delegating it.

:func:`check` reports which of them are on ``PATH`` (``qwen_status`` shows it),
and :func:`missing_message` builds the message shown when one is missing.
"""

import shutil
from collections import namedtuple

Prereq = namedtuple("Prereq", "binary arch debian purpose level")

PREREQS = (
    Prereq("bash", "bash", "bash", "run qwen_run commands", "required"),
    Prereq("pdftotext", "poppler", "poppler-utils", "PDF → text", "recommended"),
    Prereq(
        "pandoc",
        "pandoc-cli",
        "pandoc",
        "docx/odt/epub/html/rst → text",
        "recommended",
    ),
    Prereq("man", "man-db", "man-db", "man pages via qwen_run", "recommended"),
    Prereq(
        "tesseract",
        "tesseract tesseract-data-por tesseract-data-eng",
        "tesseract-ocr tesseract-ocr-por",
        "scanned PDFs (slow)",
        "optional",
    ),
    Prereq("rg", "ripgrep", "ripgrep", "narrow a command before delegating", "suggested"),
    Prereq("jq", "jq", "jq", "narrow a command before delegating", "suggested"),
)

_BY_BINARY = {p.binary: p for p in PREREQS}


def check():
    """Return one dict per :data:`PREREQS` entry, plus ``installed`` (on ``PATH``)."""
    return [
        dict(p._asdict(), installed=shutil.which(p.binary) is not None)
        for p in PREREQS
    ]


def missing_message(binary):
    """Explain that ``binary`` is missing and which package installs it.

    Raises ``KeyError`` if ``binary`` is not one of :data:`PREREQS`.
    """
    p = _BY_BINARY[binary]
    return "{} is not installed ({}): install {} (Arch) or {} (Debian/Ubuntu)".format(
        p.binary, p.purpose, p.arch, p.debian
    )

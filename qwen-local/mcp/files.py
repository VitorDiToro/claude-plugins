"""Finding and converting the local files ``qwen_read_files`` reads.

Standard library only (plus external converters, when installed):

- :func:`expand` turns files, folders (walked recursively) and globs into the
  list of files to read, skipping :data:`SKIP_DIRS`, binary files and paths
  on the sensitive-file denylist (:func:`is_sensitive`);
- :func:`convert` gives a file's text: compressed files are decompressed, PDFs
  go through ``pdftotext`` (OCR with ``tesseract`` when there is no text
  layer), documents through ``pandoc``; anything else is read as UTF-8;
- :func:`load` does both, setting aside (with the reason) each file that
  cannot be read, and stopping early (:class:`TooLarge`, :class:`Cancelled`)
  when the material is over a size bound or the call is cancelled;
  :func:`bundle` joins the texts under one header per file;
- :func:`estimate_tokens` gives the character-based token estimate used to
  size the material.
"""

import bz2
import collections
import fnmatch
import functools
import glob
import gzip
import lzma
import os
import re
import shutil
import subprocess
import tempfile

import prereqs

# Approximate characters per token for English/code text; used only to keep a
# request inside the context budget, so a coarse estimate is sufficient.
_CHARS_PER_TOKEN = 3.5

# Paths that must never be read, nor written to. A home entry (``~/...``)
# denies that file or folder and everything under it, and also its names
# (``.ssh``; ``.docker/config.json``, one after the other) wherever they sit in
# a path, as in a copy of a home folder. The other entries are glob patterns
# matched against every component of the path. Paths are resolved first, and
# all matching is case-insensitive.
SENSITIVE_DENYLIST = (
    "~/.ssh",
    "~/.gnupg",
    "~/.aws",
    "~/.config",
    "~/.claude",
    "~/.claude.json",
    "~/.codex",
    "~/.kube",
    "~/.docker/config.json",
    "~/.npmrc",
    "~/.pypirc",
    "~/.pgpass",
    "~/.my.cnf",
    "~/.vault-token",
    "~/.bash_history",
    "~/.zsh_history",
    "~/.local/share/keyrings",
    "~/.password-store",
    ".env*",
    ".mcp.json",
    "*.pem",
    "*.key",
    "*.tfstate",
    "*.tfstate.backup",
    "id_rsa*",
    "id_dsa*",
    "id_ecdsa*",
    "id_ed25519*",
    ".netrc",
    "*credentials*",
    "*secret*",
)

# Folders a walk (or a glob) never enters. A path named explicitly is read
# even inside one of them, e.g. a log from ``.qwen-local/out``.
SKIP_DIRS = {".git", "node_modules", ".qwen-local", "__pycache__", ".venv"}

# A file is binary when this many first bytes hold a NUL byte.
BINARY_PROBE = 8192
# Seconds each converter run may take.
CONVERT_TIMEOUT = 300

DECOMPRESSORS = {".gz": gzip.open, ".xz": lzma.open, ".bz2": bz2.open}
PANDOC_EXTENSIONS = {".docx", ".odt", ".epub", ".html", ".htm", ".rst"}
CONVERTIBLE = set(DECOMPRESSORS) | PANDOC_EXTENSIONS | {".pdf"}

# pandoc runs with --sandbox (pandoc 2.15 and later), so a document cannot pull
# in other files (an rst include of a denylisted file) or URLs (an html
# iframe). An older pandoc, or one whose version cannot be told, is not run:
# these formats are then read as plain text, and the others are skipped.
PANDOC_SANDBOX_VERSION = (2, 15)
PANDOC_TEXT_FALLBACK = {".html", ".htm", ".rst"}

Doc = collections.namedtuple("Doc", "path base text")
LoadResult = collections.namedtuple("LoadResult", "docs skipped")

_MAGIC = re.compile(r"[*?[]")


class ConversionError(Exception):
    """A file could not be turned into text; the message says why."""


class MissingTool(ConversionError):
    """The program needed to convert a file is not installed; the message names the package."""


class TooLarge(Exception):
    """The material is over the bound given to :func:`load`; the message says how far."""


class Cancelled(Exception):
    """The call was cancelled while the files were being read."""


def _check_cancel(cancel, path):
    if cancel is not None and cancel.is_set():
        raise Cancelled("cancelled while reading {}".format(path))


def _read_at_most(handle, limit, path):
    """All of ``handle``, or :class:`TooLarge` once it holds more than ``limit`` bytes."""
    if limit is None:
        return handle.read()
    data = handle.read(max(limit, 0) + 1)
    if len(data) > limit:
        raise TooLarge("its text passes the limit once {} is read".format(path))
    return data


def estimate_tokens(text):
    """Estimate the number of tokens in ``text`` (``int(len(text) / 3.5)``)."""
    return int(len(text) / _CHARS_PER_TOKEN)


def _holds_run(components, names):
    """Whether ``components`` holds the glob patterns ``names`` one after the other, anywhere."""
    width = len(names)
    return any(
        all(fnmatch.fnmatchcase(c, name) for c, name in zip(components[i : i + width], names))
        for i in range(len(components) - width + 1)
    )


def is_sensitive(path):
    """True if ``path`` hits :data:`SENSITIVE_DENYLIST` (case-insensitive).

    ``path`` is resolved with :func:`os.path.realpath` first, so a symlink
    cannot hide a denied target.
    """
    lowered = os.path.realpath(path).lower()
    components = [c for c in lowered.split(os.sep) if c]
    for entry in SENSITIVE_DENYLIST:
        names = [entry.lower()]
        if entry.startswith("~/"):
            # The entry itself, and anything beneath it, wherever the home is.
            base = os.path.realpath(os.path.expanduser(entry)).lower()
            if lowered == base or lowered.startswith(base + os.sep):
                return True
            names = entry[2:].lower().split("/")
        if _holds_run(components, names):
            return True
    return False


# --------------------------------------------------------------------------- #
# Expanding paths                                                             #
# --------------------------------------------------------------------------- #
def _extension(path):
    return os.path.splitext(path)[1].lower()


def _has_nul(data):
    return b"\0" in data[:BINARY_PROBE]


def _reason(exc):
    """Why a file was not read: an ``OSError``'s message without the path (so reasons group)."""
    if isinstance(exc, OSError) and exc.strerror:
        return exc.strerror
    return str(exc)


def _add(path, base, found, skipped):
    """Record ``path`` (read relative to ``base``) in ``found``, or why not in ``skipped``."""
    if is_sensitive(path):
        skipped.append((path, "sensitive"))
        return
    if not os.path.isfile(path):
        skipped.append((path, "not a regular file"))
        return
    if _extension(path) not in CONVERTIBLE:
        try:
            with open(path, "rb") as handle:
                binary = _has_nul(handle.read(BINARY_PROBE))
        except OSError as exc:
            skipped.append((path, _reason(exc)))
            return
        if binary:
            skipped.append((path, "binary"))
            return
    found.setdefault(path, base)


def _inside(path, folder):
    """Whether ``path`` is ``folder`` or lies under it (both absolute and resolved)."""
    return path == folder or path.startswith(folder.rstrip(os.sep) + os.sep)


def _excluder(exclude, root):
    """A test for the paths a walk or glob from ``root`` leaves out: those inside ``exclude``.

    A folder of ``exclude`` that holds ``root`` itself is ignored, so naming a
    folder inside the output folder still reads it.
    """
    real_root = os.path.realpath(root)
    active = [folder for folder in exclude if not _inside(real_root, folder)]
    return lambda path: any(_inside(os.path.realpath(path), folder) for folder in active)


def _walk(root, base, found, skipped, excluded):
    """Add every file under ``root``, without entering :data:`SKIP_DIRS` or sensitive folders.

    Paths for which ``excluded`` is true are left out without a word.
    """

    def unreadable(exc):
        skipped.append((exc.filename, exc.strerror or str(exc)))

    for folder, dirnames, filenames in os.walk(root, onerror=unreadable):
        kept = []
        for name in sorted(dirnames):
            sub = os.path.join(folder, name)
            if name in SKIP_DIRS or excluded(sub):
                continue
            if is_sensitive(sub):
                skipped.append((sub, "sensitive"))
                continue
            kept.append(name)
        dirnames[:] = kept
        for name in sorted(filenames):
            path = os.path.join(folder, name)
            if not excluded(path):
                _add(path, base, found, skipped)


def _glob_base(pattern):
    """The folder before the first wildcard component of the absolute ``pattern``."""
    parts = pattern.split(os.sep)
    for index, part in enumerate(parts):
        if _MAGIC.search(part):
            return os.sep.join(parts[:index]) or os.sep
    return os.path.dirname(pattern)


def expand(paths, skipped=None, exclude=()):
    """The files named by ``paths``, as a sorted list of ``(file, base)`` without duplicates.

    Each entry of ``paths`` (``~`` expanded, relative to the current folder)
    is a file (``base`` = its folder), a folder walked recursively (``base`` =
    that folder), or a glob read with ``glob.glob(recursive=True)`` (``base`` =
    the part before the first wildcard). Walks and globs leave out
    :data:`SKIP_DIRS`, and whatever lies in a folder of ``exclude`` (resolved
    absolute paths: the output folder, so a rerun does not read its own
    earlier output) unless that folder holds the walk or glob's own start; an
    explicit path inside one of them is read. Files are absolute paths.

    Files that are left out (sensitive, binary, not a regular file,
    unreadable) are appended to ``skipped``, when given, as ``(path, reason)``.

    Raises ``FileNotFoundError`` naming a path or glob that matches nothing,
    and ``PermissionError`` for an explicitly named sensitive path.
    """
    if skipped is None:
        skipped = []
    found = {}
    for raw in paths:
        path = os.path.abspath(os.path.expanduser(raw))
        if os.path.lexists(path):
            if is_sensitive(path):
                raise PermissionError("{} matches the sensitive-file denylist".format(raw))
            if os.path.isdir(path):
                _walk(path, path, found, skipped, _excluder(exclude, path))
            else:
                _add(path, os.path.dirname(path), found, skipped)
        elif _MAGIC.search(raw):
            base = _glob_base(path)
            excluded = _excluder(exclude, base)
            matches = sorted(glob.glob(path, recursive=True))
            if not matches:
                raise FileNotFoundError("nothing matches {}".format(raw))
            for match in matches:
                if SKIP_DIRS.intersection(os.path.relpath(match, base).split(os.sep)):
                    continue
                if excluded(match):
                    continue
                if os.path.isdir(match):
                    if is_sensitive(match):
                        skipped.append((match, "sensitive"))
                    else:
                        _walk(match, base, found, skipped, excluded)
                else:
                    _add(match, base, found, skipped)
        else:
            raise FileNotFoundError("no such file or folder: {}".format(raw))
    return sorted(found.items())


# --------------------------------------------------------------------------- #
# Converting                                                                  #
# --------------------------------------------------------------------------- #
def _decode(data):
    return data.decode("utf-8", errors="replace")


def _missing(binary):
    try:
        return prereqs.missing_message(binary)
    except KeyError:
        return "{} is not installed".format(binary)


def _run_tool(argv):
    """Run a converter and return its standard output as text.

    Raises :class:`MissingTool` when the program is not installed and
    :class:`ConversionError` when it fails or takes over :data:`CONVERT_TIMEOUT`.
    """
    if shutil.which(argv[0]) is None:
        raise MissingTool(_missing(argv[0]))
    try:
        done = subprocess.run(
            argv,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            timeout=CONVERT_TIMEOUT,
        )
    except subprocess.TimeoutExpired as exc:
        raise ConversionError(
            "{} took more than {} s".format(argv[0], CONVERT_TIMEOUT)
        ) from exc
    except OSError as exc:
        raise ConversionError("{} could not run: {}".format(argv[0], exc)) from exc
    if done.returncode != 0:
        errors = _decode(done.stderr).strip().splitlines()
        raise ConversionError("{} failed (exit {}){}".format(
            argv[0], done.returncode, ": " + errors[-1] if errors else ""
        ))
    return _decode(done.stdout)


def _decompress(path, limit=None):
    try:
        with DECOMPRESSORS[_extension(path)](path, "rb") as handle:
            data = _read_at_most(handle, limit, path)
    except (OSError, EOFError, lzma.LZMAError) as exc:
        raise ConversionError("could not decompress: {}".format(exc)) from exc
    if _has_nul(data):
        raise ConversionError("binary (once decompressed)")
    return _decode(data)


def _ocr(path, cancel=None):
    """OCR every page of the PDF ``path`` (Portuguese and English when available).

    Raises :class:`Cancelled` between pages once ``cancel`` is set.
    """
    langs = _run_tool(["tesseract", "--list-langs"]).split()
    lang = "por+eng" if "por" in langs else "eng"
    with tempfile.TemporaryDirectory(prefix="qwen-local-ocr-") as tmp:
        _run_tool(["pdftoppm", "-r", "300", "-png", path, os.path.join(tmp, "page")])
        texts = []
        for page in sorted(glob.glob(os.path.join(tmp, "page*.png"))):
            _check_cancel(cancel, path)
            texts.append(_run_tool(["tesseract", page, "-", "-l", lang]))
        return "\n".join(texts)


@functools.lru_cache(maxsize=None)
def _pandoc_version(binary):
    """The version of the pandoc at ``binary``, as a tuple of ints; ``None`` if it cannot be told.

    Cached per binary: ``pandoc --version`` runs once.
    """
    try:
        lines = _run_tool([binary, "--version"]).splitlines()
    except ConversionError:
        return None
    match = re.match(r"pandoc\S*\s+(\d+(?:\.\d+)*)", lines[0]) if lines else None
    return tuple(int(n) for n in match.group(1).split(".")) if match else None


PANDOC_NOTE = (
    "pandoc runs with --sandbox, which needs pandoc 2.15 or later; with an older pandoc (or one "
    "whose version cannot be read), .docx/.odt/.epub files are refused and .html/.rst files are "
    "read as plain text"
)


def pandoc_status():
    """The installed pandoc's ``version`` (or ``None``), its ``sandbox`` support and a ``note``."""
    binary = shutil.which("pandoc")
    version = _pandoc_version(binary) if binary else None
    return {
        "version": ".".join(map(str, version)) if version else None,
        "sandbox": version is not None and version >= PANDOC_SANDBOX_VERSION,
        "note": PANDOC_NOTE,
    }


def _pandoc_text(path):
    """Convert ``path`` with a sandboxed pandoc, or fall back when pandoc cannot be sandboxed."""
    binary = shutil.which("pandoc")
    if binary is None:
        raise MissingTool(_missing("pandoc"))
    version = _pandoc_version(binary)
    if version is None or version < PANDOC_SANDBOX_VERSION:
        if _extension(path) in PANDOC_TEXT_FALLBACK:
            return _read_text(path)
        raise ConversionError(
            "converting {} safely needs pandoc 2.15 or later (for --sandbox); the installed "
            "pandoc is {}".format(
                _extension(path),
                ".".join(map(str, version)) if version else "of an unknown version",
            )
        )
    return _run_tool([binary, "--sandbox", "-t", "plain", "--wrap=none", path])


def _read_text(path, limit=None):
    with open(path, "rb") as handle:
        return _decode(_read_at_most(handle, limit, path))


def _pdf_text(path, cancel=None):
    text = _run_tool(["pdftotext", "-layout", path, "-"])
    if text.strip():
        return text
    if shutil.which("tesseract") is None:
        raise MissingTool(
            "the PDF has no text layer (scanned?) and reading it needs OCR: "
            + _missing("tesseract")
        )
    return _ocr(path, cancel)


def convert(path, *, limit=None, cancel=None):
    """The text of the file ``path``, chosen by its extension.

    ``.gz``/``.xz``/``.bz2`` are decompressed; ``.pdf`` goes through
    ``pdftotext -layout``, or OCR when that gives no text; ``.docx``, ``.odt``,
    ``.epub``, ``.html``, ``.htm`` and ``.rst`` go through ``pandoc --sandbox
    -t plain`` (see :data:`PANDOC_SANDBOX_VERSION` for an older pandoc).
    Anything else is read as UTF-8, invalid bytes replaced.

    A file read or decompressed directly stops at ``limit`` bytes (raising
    :class:`TooLarge`), and OCR stops between pages once ``cancel`` is set
    (raising :class:`Cancelled`). Raises :class:`MissingTool`,
    :class:`ConversionError` or ``OSError``.
    """
    ext = _extension(path)
    if ext in DECOMPRESSORS:
        return _decompress(path, limit)
    if ext == ".pdf":
        return _pdf_text(path, cancel)
    if ext in PANDOC_EXTENSIONS:
        return _pandoc_text(path)
    return _read_text(path, limit)


def _size(path):
    try:
        return os.stat(path).st_size
    except OSError:
        return 0  # reading it will fail, and say why


def load(paths, *, exclude=(), max_chars=None, cancel=None):
    """Expand ``paths`` (without ``exclude``) and convert each file; return a :class:`LoadResult`.

    ``docs`` holds a :class:`Doc` per file read, in :func:`expand`'s order;
    ``skipped`` the ``(path, reason)`` of each file left out, sorted, so a
    missing converter costs only that file.

    With ``max_chars``, the material is refused with :class:`TooLarge` as
    early as can be told: before anything is read, when the files read as
    plain text add up to more bytes than that (a PDF or a document can be far
    larger than its text, so those are counted once converted); while
    decompressing; and as soon as the text read so far passes it. ``cancel``
    (a ``threading.Event``) is checked before each file and between OCR
    pages, raising :class:`Cancelled`. Raises what :func:`expand` raises.
    """
    skipped = []
    found = expand(paths, skipped, exclude)
    if max_chars is not None:
        plain = sum(_size(path) for path, _ in found if _extension(path) not in CONVERTIBLE)
        if plain > max_chars:
            raise TooLarge("its files come to {:,} bytes (~{:.1f} MB)".format(plain, plain / 1e6))
    docs = []
    total = 0
    for path, base in found:
        _check_cancel(cancel, path)
        limit = None if max_chars is None else max_chars - total
        try:
            text = convert(path, limit=limit, cancel=cancel)
        except (ConversionError, OSError) as exc:
            skipped.append((path, _reason(exc)))
            continue
        total += len(text)
        if max_chars is not None and total > max_chars:
            raise TooLarge("its text passes the limit once {} is read".format(path))
        docs.append(Doc(path, base, text))
    return LoadResult(docs, sorted(skipped))


def bundle(docs):
    """The texts of ``docs`` joined, each under a ``===== <path> =====`` line."""
    sections = []
    for doc in docs:
        text = doc.text if not doc.text or doc.text.endswith("\n") else doc.text + "\n"
        sections.append("===== {} =====\n{}".format(doc.path, text))
    return "\n".join(sections)

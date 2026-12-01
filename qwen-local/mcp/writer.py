"""Writing a tool's result to a file (``output_path``).

Standard library only. :func:`check_target` refuses a destination before any
command or model runs; :func:`write_text` then writes the result atomically.
:func:`mirror_path` maps an input file to its place under an output folder,
and :func:`sample` gives the short beginning returned instead of the full text.
"""

import os
import secrets

import files

SAMPLE_CHARS = 300


class WriteRefused(Exception):
    """The destination may not be written: sensitive, a directory, or already there."""


def check_target(path, *, overwrite):
    """Return ``path`` as an absolute path (``~`` expanded) if it may be written.

    Raises :class:`WriteRefused` when the path matches the sensitive-file
    denylist, is an existing directory, already exists and ``overwrite`` is
    false, or when its nearest existing folder is a file or is not writable
    (so the file, or the folders leading to it, could not be created).
    """
    target = os.path.abspath(os.path.expanduser(path))
    if files.is_sensitive(target):
        raise WriteRefused("{} matches the sensitive-file denylist".format(target))
    if os.path.isdir(target):
        raise WriteRefused("{} is a directory".format(target))
    if os.path.lexists(target) and not overwrite:
        raise WriteRefused("{} already exists; pass overwrite=true to replace it".format(target))
    parent = os.path.dirname(target)
    while not os.path.lexists(parent):
        parent = os.path.dirname(parent)
    if not os.path.isdir(parent):
        raise WriteRefused("{} cannot be created: {} is not a directory".format(target, parent))
    if not os.access(parent, os.W_OK | os.X_OK):
        raise WriteRefused("{} cannot be created: {} is not writable".format(target, parent))
    return target


def count_lines(text):
    """Number of lines in ``text``: each ``"\\n"`` ends one, and so does the end of a last unended line.

    This is the count of the line numbers the digest gives the text.
    """
    return text.count("\n") + (1 if text and not text.endswith("\n") else 0)


def write_text(path, text):
    """Write ``text`` to ``path`` atomically; return ``{"path", "lines", "chars"}``.

    Missing parent folders are created. The text goes to a temporary file in
    the same folder, which then replaces ``path``, so a reader never sees half
    a file and a failure leaves no temporary file behind. The new file gets
    the usual permissions (``0o666`` less the umask).
    """
    folder = os.path.dirname(path) or "."
    os.makedirs(folder, exist_ok=True)
    temp = os.path.join(
        folder, ".{}.{}.tmp".format(os.path.basename(path), secrets.token_hex(4))
    )
    fd = os.open(temp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o666)
    try:
        with open(fd, "w", encoding="utf-8", errors="replace", newline="") as handle:
            handle.write(text)
        os.replace(temp, path)
    except BaseException:
        try:
            os.remove(temp)
        except OSError:
            pass
        raise
    return {"path": path, "lines": count_lines(text), "chars": len(text)}


def mirror_path(src, base, out_dir):
    """The place of ``src`` under ``out_dir``: ``out_dir/<src relative to base>``."""
    return os.path.join(out_dir, os.path.relpath(src, base))


def sample(text, n=SAMPLE_CHARS):
    """The first ``n`` characters of ``text``, ending in ``…`` when it was cut."""
    if len(text) <= n:
        return text
    return text[: n - 1] + "…"

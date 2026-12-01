"""Reading and bounding local text files for delegation to the local model.

Standard library only. Two helpers back the ``qwen_read_files`` tool:

- :func:`gather` reads and concatenates text files after two safety checks: the
  resolved path must live inside one of the configured roots, and it must not
  match the sensitive-file denylist.
- :func:`estimate_tokens` gives a cheap character-based token estimate used to
  keep a request under the model's context budget.
"""

import fnmatch
import os

# Approximate characters per token for English/code text; used only to keep a
# request inside the context budget, so a coarse estimate is sufficient.
_CHARS_PER_TOKEN = 3.5

# Paths that must never be read, regardless of the configured roots. Entries
# that look like directories (``~/...``) deny that directory and everything
# under it; the remaining entries are glob patterns matched against the whole
# resolved path and against every path component. All matching is
# case-insensitive.
SENSITIVE_DENYLIST = (
    "~/.ssh",
    "~/.gnupg",
    "~/.aws",
    "~/.config",
    "~/.claude",
    "~/.codex",
    ".env*",
    "*.pem",
    "*.key",
    "id_*",
    ".netrc",
    "*credentials*",
    "*secret*",
)


def estimate_tokens(text):
    """Estimate the number of tokens in ``text`` (``int(len(text) / 3.5)``)."""
    return int(len(text) / _CHARS_PER_TOKEN)


def _within_roots(real_path, real_roots):
    """True if ``real_path`` is one of ``real_roots`` or lives beneath one."""
    for root in real_roots:
        if real_path == root or real_path.startswith(root + os.sep):
            return True
    return False


def _is_sensitive(real_path):
    """True if ``real_path`` hits the sensitive-file denylist (case-insensitive)."""
    lowered = real_path.lower()
    components = [c for c in lowered.split(os.sep) if c]
    for entry in SENSITIVE_DENYLIST:
        if entry.startswith("~") or os.sep in entry:
            # Directory entry: deny the expanded directory and anything beneath
            # it, wherever the user's home happens to be.
            base = os.path.realpath(os.path.expanduser(entry)).lower()
            if lowered == base or lowered.startswith(base + os.sep):
                return True
        # Match the entry's final component (a glob) against the whole resolved
        # path and against every path component, so e.g. a ``.ssh`` directory or
        # an ``id_rsa`` file is refused no matter where it sits.
        pattern = os.path.basename(entry.rstrip("/")).lstrip("~").lower()
        if not pattern:
            continue
        if fnmatch.fnmatchcase(lowered, pattern):
            return True
        if any(fnmatch.fnmatchcase(c, pattern) for c in components):
            return True
    return False


def gather(paths, roots):
    """Read ``paths`` and return their concatenated contents with headers.

    Each path is resolved with :func:`os.path.realpath` and must live inside one
    of ``roots`` (also resolved) and not match the sensitive-file denylist.

    Raises
    ------
    PermissionError
        If a path resolves outside every root, or matches the denylist.
    OSError
        If a permitted file cannot be opened or read.
    """
    real_roots = [os.path.realpath(r) for r in roots]
    chunks = []
    for path in paths:
        real_path = os.path.realpath(path)
        if not _within_roots(real_path, real_roots):
            raise PermissionError(
                "path is outside the allowed roots: {}".format(path)
            )
        if _is_sensitive(real_path):
            raise PermissionError(
                "path matches the sensitive-file denylist: {}".format(path)
            )
        with open(real_path, "r", encoding="utf-8", errors="replace") as handle:
            content = handle.read()
        chunks.append("===== {} =====\n{}".format(path, content))
    return "\n\n".join(chunks)

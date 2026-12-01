"""The ``.qwen-local/`` folder: saved full outputs, the run log and retention.

Standard library only. Layout under the store's root::

    .gitignore    -- "*", so the folder never shows up in the project's git status
    out/<id>.log  -- the full material of one call (cleaned output or converted text)
    runs.jsonl    -- one JSON line per call

Logs in ``out/`` older than seven days are removed by :meth:`Store.prune`,
which the server runs at startup.
"""

import datetime
import itertools
import json
import os
import secrets
import threading
import time

RETENTION_DAYS = 7

# Suffix counter for record ids: unique within this process, and started at a
# random value so two server processes are unlikely to collide in one second.
_ID_SUFFIX = itertools.count(secrets.randbelow(1 << 24))

# Serializes appends to runs.jsonl: tool calls run concurrently in threads.
_APPEND_LOCK = threading.Lock()


class Store:
    """The ``.qwen-local/`` folder rooted at ``root`` (resolved to an absolute path)."""

    def __init__(self, root):
        self.root = os.path.abspath(root)
        self.out_dir = os.path.join(self.root, "out")
        self.runs_path = os.path.join(self.root, "runs.jsonl")

    def ensure(self):
        """Create ``out/`` and a ``.gitignore`` containing ``*`` (kept if present)."""
        os.makedirs(self.out_dir, exist_ok=True)
        gitignore = os.path.join(self.root, ".gitignore")
        if not os.path.exists(gitignore):
            with open(gitignore, "w", encoding="utf-8") as handle:
                handle.write("*\n")

    def new_id(self):
        """Return a new record id, ``YYYYMMDD-HHMMSS-xxxxxx`` (local time, 6 hex digits)."""
        suffix = next(_ID_SUFFIX) % (1 << 24)
        return "{}-{:06x}".format(time.strftime("%Y%m%d-%H%M%S"), suffix)

    def write_log(self, rec_id, text):
        """Save ``text`` as ``out/<rec_id>.log``; return the file's absolute path."""
        self.ensure()
        path = os.path.join(self.out_dir, rec_id + ".log")
        with open(path, "w", encoding="utf-8", errors="replace", newline="") as handle:
            handle.write(text)
        return path

    def append_run(self, entry):
        """Append ``entry`` to ``runs.jsonl`` as one JSON line, with an ISO-8601 ``time``."""
        self.ensure()
        stamp = datetime.datetime.now().astimezone().isoformat(timespec="seconds")
        record = {"time": stamp, **entry}
        line = json.dumps(record, ensure_ascii=False, default=str) + "\n"
        with _APPEND_LOCK:
            with open(self.runs_path, "a", encoding="utf-8", errors="replace") as handle:
                handle.write(line)

    def prune(self, days=RETENTION_DAYS, now=None):
        """Remove ``out/*.log`` files last modified more than ``days`` ago.

        ``now`` is a Unix timestamp (default: the current time). Returns the
        number of files removed. Best effort: a missing folder (the root is
        never created here) or a file that cannot be listed or removed is
        skipped, so a cleanup problem never stops the server from starting.
        """
        cutoff = (time.time() if now is None else now) - days * 24 * 60 * 60
        removed = 0
        try:
            entries = list(os.scandir(self.out_dir))
        except OSError:
            return 0
        for entry in entries:
            if not entry.name.endswith(".log"):
                continue
            try:
                if entry.is_file(follow_symlinks=False) and entry.stat().st_mtime < cutoff:
                    os.remove(entry.path)
                    removed += 1
            except OSError:
                continue
        return removed

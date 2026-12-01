"""Run a shell command the way Claude's own Bash would, for ``qwen_run``.

Standard library only. :func:`execute` runs one command line in the user's
interactive bash (``bash -ic``), so ``~/.bashrc`` is loaded and the tools it
puts on ``PATH`` (``mise`` and the like) are found. The command gets:

- ``stdin`` from ``/dev/null``, so an interactive program cannot hang the server;
- stdout and stderr merged into one stream, in the order they are written;
- its own session and process group, with no controlling terminal, so a
  timeout or a cancellation ends every process it started;
- at most :data:`MAX_CAPTURE_BYTES` of its output kept.

:func:`clean` removes terminal escape sequences, backspace overstrikes (man
pages) and ``\\r`` progress redraws, so each line reads as a terminal finally
shows it.
"""

import collections
import os
import re
import selectors
import signal
import subprocess
import threading
import time

MAX_CAPTURE_BYTES = 64 * 1024 * 1024
TRUNCATION_MARKER = "[qwen-local: output truncated at 64 MiB]"

# After SIGTERM, how long the command's processes get to end before SIGKILL.
KILL_GRACE_S = 5
# After the shell exits, how long a background process may keep the output
# pipe open before it is ended too (``npm run dev &``, ``sleep 99 & echo ok``).
PIPE_GRACE_S = 2

_POLL_S = 0.05
_READ_SIZE = 64 * 1024

CommandResult = collections.namedtuple(
    "CommandResult", "exit_code timed_out cancelled output duration_s truncated"
)
CommandResult.__doc__ = """The outcome of :func:`execute`.

``exit_code`` is the shell's exit status, or ``None`` when the command was
ended because it timed out or was cancelled. ``output`` is the merged
stdout/stderr, decoded as UTF-8 with replacement and passed through
:func:`clean`; when ``truncated``, it ends with :data:`TRUNCATION_MARKER`.
``duration_s`` is the wall-clock time in seconds.
"""

# ESC-introduced sequences: CSI (colors, cursor moves, erase), OSC (window
# title, hyperlinks; ended by BEL or ST), DCS/SOS/PM/APC strings, and the short
# escapes such as ``ESC ( B`` (``tput sgr0``), ``ESC =`` or ``ESC 7``. An OSC or
# DCS string never spans a line: one left unterminated loses only its
# introducer, not the lines up to the next terminator.
_ESCAPE_RE = re.compile(
    r"\x1b(?:"
    r"\[[0-?]*[ -/]*[@-~]"
    r"|\][^\x07\x1b\n]*(?:\x07|\x1b\\)"
    r"|[PX^_][^\x1b\n]*\x1b\\"
    r"|[ -/]*[0-~]"
    r")"
)


def clean(text):
    """Return ``text`` as a terminal would finally show it, line by line.

    Escape sequences are dropped; in each line, only the text after the last
    ``\\r`` is kept (progress redraws; a ``\\r`` just before the newline, as in
    ``\\r\\n``, is a line ending, not a redraw); then each backspace erases the
    character before it, which resolves man-page overstrikes (``N\\bN`` bold,
    ``_\\bu`` underline) to the plain character.
    """
    text = _ESCAPE_RE.sub("", text)
    if "\r" not in text and "\b" not in text:
        return text
    return "\n".join(
        _final_line(line) if "\r" in line or "\b" in line else line
        for line in text.split("\n")
    )


def _final_line(line):
    line = line.rstrip("\r")
    line = line[line.rfind("\r") + 1:]
    if "\b" not in line:
        return line
    kept = []
    for char in line:
        if char != "\b":
            kept.append(char)
        elif kept:
            kept.pop()
    return "".join(kept)


class _Drain:
    """Read a pipe in a background thread, keeping at most ``limit`` bytes.

    Bytes past the limit are read and discarded, so the command never blocks
    on a full pipe. ``done`` is set at end of file, or once :meth:`stop` ends
    the reading early.
    """

    def __init__(self, pipe, limit):
        self._fd = pipe.fileno()
        self._limit = limit
        self._chunks = []
        self._kept = 0
        self.truncated = False
        self.done = threading.Event()
        self._halt = threading.Event()
        self._thread = threading.Thread(target=self._read, name="qwen-local-drain", daemon=True)
        self._thread.start()

    def _read(self):
        try:
            with selectors.DefaultSelector() as selector:
                selector.register(self._fd, selectors.EVENT_READ)
                while not self._halt.is_set():
                    if not selector.select(_POLL_S):
                        continue
                    data = os.read(self._fd, _READ_SIZE)
                    if not data:
                        return
                    self._keep(data)
        finally:
            self.done.set()

    def _keep(self, data):
        room = self._limit - self._kept
        if len(data) > room:
            self.truncated = True
            data = data[:room]
        if data:
            self._chunks.append(data)
            self._kept += len(data)

    def stop(self):
        """Stop reading, if end of file has not been reached, and wait for the thread."""
        self._halt.set()
        self._thread.join()

    def data(self):
        return b"".join(self._chunks)


def _signal_group(pgid, sig):
    try:
        os.killpg(pgid, sig)
    except (ProcessLookupError, PermissionError):
        pass  # the group is gone, or only processes we may not signal are left


def _wait_until(condition, seconds):
    """Poll ``condition()`` for up to ``seconds``; return whether it became true."""
    deadline = time.monotonic() + seconds
    while not condition():
        if time.monotonic() >= deadline:
            return False
        time.sleep(_POLL_S)
    return True


def _group_alive(pgid):
    """True while any process of the group ``pgid`` exists (a zombie counts until reaped)."""
    try:
        os.killpg(pgid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        pass  # only processes we may not signal are left
    return True


def _end_group(proc, drain):
    """End every process of the command: SIGTERM, then SIGKILL after :data:`KILL_GRACE_S`.

    The group has ended once the shell is reaped and no process of the group
    is left. The output pipe says nothing about that: a child that ignores
    SIGTERM may write to a file and not hold the pipe at all.
    """
    _signal_group(proc.pid, signal.SIGTERM)
    if not _wait_until(lambda: proc.poll() is not None and not _group_alive(proc.pid),
                       KILL_GRACE_S):
        _signal_group(proc.pid, signal.SIGKILL)
    drain.done.wait(PIPE_GRACE_S)  # what they wrote before dying may still be in the pipe


def execute(command, *, cwd, timeout_s, cancel=None):
    """Run ``command`` in the user's interactive bash in ``cwd``; return a :class:`CommandResult`.

    The command may be any bash command line (pipes, ``&&``, redirections,
    heredocs). Once ``timeout_s`` seconds pass, or ``cancel`` (a
    ``threading.Event``) is set, its whole process group gets SIGTERM, then
    SIGKILL after :data:`KILL_GRACE_S`; the output up to then is kept. When
    the shell exits but a background process it started still holds the
    output open, that process is ended after :data:`PIPE_GRACE_S`.

    Raises ``FileNotFoundError`` or ``NotADirectoryError`` for a bad ``cwd``.
    """
    started = time.monotonic()
    # bash's own stderr is /dev/null: that drops the two "no job control"
    # warnings an interactive shell prints without a terminal, whatever the
    # language. The first ``exec 2>&1`` sends bash's errors about the command
    # line itself (a syntax error) into the output. While the command runs,
    # the outer shell's stderr is /dev/null again, so its own reports stay out
    # of the output (it prints a ``tcsetattr`` error when the subshell dies
    # from a signal), and the inner ``exec 2>&1`` merges the command's stderr
    # into the output. The subshell stops the interactive shell from printing
    # "exit" for the ``exit`` builtin, and the newlines let the command end in
    # a comment or a heredoc.
    proc = subprocess.Popen(
        ["bash", "-ic", "exec 2>&1\n{ (\nexec 2>&1\n" + command + "\n) ; } 2>/dev/null"],
        cwd=cwd,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        start_new_session=True,
    )
    drain = _Drain(proc.stdout, MAX_CAPTURE_BYTES)
    timed_out = cancelled = False
    try:
        deadline = started + timeout_s
        while proc.poll() is None:
            if cancel is not None and cancel.is_set():
                cancelled = True
                break
            if time.monotonic() >= deadline:
                timed_out = True
                break
            time.sleep(_POLL_S)
        if timed_out or cancelled or not drain.done.wait(PIPE_GRACE_S):
            _end_group(proc, drain)
    finally:
        if proc.poll() is None:  # only on an unexpected error above
            _signal_group(proc.pid, signal.SIGKILL)
        drain.stop()
        proc.stdout.close()
        proc.wait()

    output = clean(drain.data().decode("utf-8", errors="replace"))
    if drain.truncated:
        if output and not output.endswith("\n"):
            output += "\n"
        output += TRUNCATION_MARKER + "\n"
    return CommandResult(
        exit_code=None if timed_out or cancelled else proc.returncode,
        timed_out=timed_out,
        cancelled=cancelled,
        output=output,
        duration_s=time.monotonic() - started,
        truncated=drain.truncated,
    )

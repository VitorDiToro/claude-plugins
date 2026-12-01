"""Tests for the command executor: running in the user's interactive bash, and cleanup.

Every test runs bash with ``HOME`` pointing at a temporary folder whose
``.bashrc`` exports ``QL_MARK`` only in an interactive shell, so the results
never depend on the real user's ``~/.bashrc``.

Run with::

    cd qwen-local/mcp && python3 -m unittest discover -s tests -p 'test_*.py'
"""

import os
import signal
import tempfile
import threading
import time
import unittest
from unittest import mock

import run

BASHRC = "[[ $- != *i* ]] && return\nexport QL_MARK=yes\n"


def _alive(pid):
    """True while ``pid`` is a running (not zombie) process."""
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    try:
        with open("/proc/{}/stat".format(pid), encoding="ascii") as handle:
            return handle.read().rsplit(")", 1)[1].split()[0] != "Z"
    except (OSError, IndexError):
        return True


def _wait_gone(pid, seconds=3.0):
    """Wait up to ``seconds`` for ``pid`` to stop running; return True if it did."""
    deadline = time.monotonic() + seconds
    while _alive(pid):
        if time.monotonic() >= deadline:
            return False
        time.sleep(0.05)
    return True


class ExecuteTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        home = os.path.join(tmp.name, "home")
        os.mkdir(home)
        with open(os.path.join(home, ".bashrc"), "w", encoding="utf-8") as handle:
            handle.write(BASHRC)
        self.tmp = os.path.join(tmp.name, "work")
        os.mkdir(self.tmp)
        environ = mock.patch.dict(os.environ, {"HOME": home})
        environ.start()
        self.addCleanup(environ.stop)
        for name in ("QL_MARK", "HISTFILE"):
            os.environ.pop(name, None)

    def _pid_file(self):
        with open(os.path.join(self.tmp, "pid"), encoding="ascii") as handle:
            pid = int(handle.read())
        self.addCleanup(_kill_quietly, pid)
        return pid

    def test_exit_code_and_merged_stream(self):
        r = run.execute("echo out; echo err >&2; exit 3", cwd=self.tmp, timeout_s=10)
        self.assertEqual((r.exit_code, r.output), (3, "out\nerr\n"))
        self.assertEqual((r.timed_out, r.cancelled, r.truncated), (False, False, False))
        self.assertGreaterEqual(r.duration_s, 0)

    def test_no_bash_warnings_and_no_exit_artifact(self):
        r = run.execute("exit 0", cwd=self.tmp, timeout_s=10)
        self.assertEqual((r.exit_code, r.output), (0, ""))

    def test_bashrc_loaded_interactive_only(self):
        r = run.execute("echo $QL_MARK", cwd=self.tmp, timeout_s=10)
        self.assertEqual(r.output, "yes\n")

    def test_history_bang_and_heredoc(self):
        self.assertEqual(run.execute('echo "oi!"', cwd=self.tmp, timeout_s=10).output, "oi!\n")
        r = run.execute("cat <<'EOF'\nline 1\nline $2\nEOF", cwd=self.tmp, timeout_s=10)
        self.assertEqual((r.exit_code, r.output), (0, "line 1\nline $2\n"))

    def test_syntax_error_reaches_output(self):
        r = run.execute('echo "unterminated', cwd=self.tmp, timeout_s=10)
        self.assertEqual(r.exit_code, 2)
        self.assertIn("bash", r.output)

    def test_stdin_is_closed(self):
        r = run.execute("cat", cwd=self.tmp, timeout_s=10)
        self.assertEqual((r.exit_code, r.output, r.timed_out), (0, "", False))
        self.assertLess(r.duration_s, 5)

    def test_cwd(self):
        r = run.execute("pwd", cwd=self.tmp, timeout_s=10)
        self.assertEqual(r.output, os.path.realpath(self.tmp) + "\n")

    def test_bad_cwd_raises(self):
        with self.assertRaises(FileNotFoundError):
            run.execute("true", cwd=os.path.join(self.tmp, "missing"), timeout_s=10)
        a_file = os.path.join(self.tmp, "a-file")
        open(a_file, "w", encoding="utf-8").close()
        with self.assertRaises(NotADirectoryError):
            run.execute("true", cwd=a_file, timeout_s=10)

    def test_timeout_kills_group(self):
        r = run.execute("sleep 30 & echo $! > pid; wait", cwd=self.tmp, timeout_s=1)
        pid = self._pid_file()
        self.assertTrue(r.timed_out)
        self.assertFalse(r.cancelled)
        self.assertIsNone(r.exit_code)
        self.assertGreaterEqual(r.duration_s, 1)
        self.assertLess(r.duration_s, 8)
        self.assertTrue(_wait_gone(pid), "background sleep survived the timeout")

    def test_timeout_keeps_output_without_shell_noise(self):
        r = run.execute("echo started; sleep 30; echo never", cwd=self.tmp, timeout_s=1)
        self.assertTrue(r.timed_out)
        self.assertEqual(r.output, "started\n")

    def test_sigterm_ignored_escalates_to_sigkill(self):
        with mock.patch.object(run, "KILL_GRACE_S", 0.5):
            r = run.execute("trap '' TERM; sleep 30 & echo $! > pid; wait",
                            cwd=self.tmp, timeout_s=1)
        pid = self._pid_file()
        self.assertTrue(r.timed_out)
        self.assertLess(r.duration_s, 4)
        self.assertTrue(_wait_gone(pid), "a process ignoring SIGTERM survived")

    def test_sigterm_ignored_without_the_pipe_escalates_to_sigkill(self):
        # The child's output goes elsewhere, so the pipe reaches EOF as soon as
        # the shell dies; the group must still get SIGKILL.
        command = ("bash -c 'trap \"\" TERM; exec sleep 120' >/dev/null 2>&1 & "
                   "echo $! > pid; sleep 30")
        with mock.patch.object(run, "KILL_GRACE_S", 0.5):
            r = run.execute(command, cwd=self.tmp, timeout_s=1)
        pid = self._pid_file()
        self.assertTrue(r.timed_out)
        self.assertLess(r.duration_s, 4)
        self.assertTrue(_wait_gone(pid), "a TERM-ignoring child off the pipe survived")

    def test_command_killed_by_signal_has_no_shell_noise(self):
        r = run.execute("echo before; kill -TERM $BASHPID; echo after", cwd=self.tmp,
                        timeout_s=10)
        self.assertEqual((r.exit_code, r.output), (143, "before\n"))

    def test_background_child_holding_pipe(self):
        r = run.execute("sleep 30 & echo $! > pid; echo done", cwd=self.tmp, timeout_s=60)
        pid = self._pid_file()
        self.assertLess(r.duration_s, 5)
        self.assertIn("done", r.output)
        self.assertFalse(r.timed_out)
        self.assertEqual(r.exit_code, 0)
        self.assertTrue(_wait_gone(pid), "background sleep left running")

    def test_cancel_kills(self):
        cancel = threading.Event()
        timer = threading.Timer(0.5, cancel.set)
        timer.start()
        self.addCleanup(timer.join)
        self.addCleanup(timer.cancel)
        r = run.execute("sleep 30 & echo $! > pid; wait", cwd=self.tmp, timeout_s=60,
                        cancel=cancel)
        pid = self._pid_file()
        self.assertTrue(r.cancelled)
        self.assertFalse(r.timed_out)
        self.assertIsNone(r.exit_code)
        self.assertEqual(r.output, "")
        self.assertLess(r.duration_s, 5)
        self.assertTrue(_wait_gone(pid), "background sleep survived the cancellation")

    def test_non_utf8_output(self):
        r = run.execute(r"printf '\xff\xfe ok'", cwd=self.tmp, timeout_s=10)
        self.assertEqual(r.exit_code, 0)
        self.assertIn("ok", r.output)
        self.assertIn("�", r.output)

    def test_truncates_huge_output(self):
        with mock.patch.object(run, "MAX_CAPTURE_BYTES", 1000):
            r = run.execute("seq 1 100000", cwd=self.tmp, timeout_s=30)
        self.assertTrue(r.truncated)
        self.assertEqual(r.exit_code, 0)  # the rest was drained, not cut off with SIGPIPE
        self.assertTrue(r.output.startswith("1\n2\n3\n"))
        self.assertTrue(r.output.endswith("\n" + run.TRUNCATION_MARKER + "\n"))
        self.assertLessEqual(len(r.output), 1000 + len(run.TRUNCATION_MARKER) + 2)


class CleanTest(unittest.TestCase):
    def test_constants(self):
        self.assertEqual(run.MAX_CAPTURE_BYTES, 64 * 1024 * 1024)
        self.assertEqual(run.TRUNCATION_MARKER, "[qwen-local: output truncated at 64 MiB]")

    def test_clean_ansi_overstrike_and_cr(self):
        self.assertEqual(run.clean("\x1b[31mred\x1b[0m"), "red")
        self.assertEqual(run.clean("N\bNA\bAM\bME\bE"), "NAME")
        self.assertEqual(run.clean("_\bu_\bl"), "ul")
        self.assertEqual(run.clean("10%\r50%\r100%\n"), "100%\n")
        self.assertEqual(run.clean("\x1b]0;title\x07x"), "x")

    def test_clean_other_escapes_and_line_endings(self):
        self.assertEqual(run.clean("\x1b(B\x1b[mplain"), "plain")  # tput sgr0
        self.assertEqual(run.clean("\x1b]8;;http://x\x1b\\link\x1b]8;;\x1b\\"), "link")
        self.assertEqual(run.clean("\x1b[2K\rDone\n"), "Done\n")
        self.assertEqual(run.clean("a\r\nb\r\n"), "a\nb\n")
        self.assertEqual(run.clean("10%\r100%\r\nnext\n"), "100%\nnext\n")
        self.assertEqual(run.clean("one\ttab\nkept\n"), "one\ttab\nkept\n")

    def test_unterminated_string_escape_keeps_later_lines(self):
        osc = run.clean("start \x1b]8;;http://x\nERROR: important\n...more\x1b\\ end")
        self.assertIn("\nERROR: important\n", osc)
        self.assertEqual(osc.count("\n"), 2)
        dcs = run.clean("a \x1bPq\nERROR: kept\n\x1b\\ b")
        self.assertIn("\nERROR: kept\n", dcs)


def _kill_quietly(pid):
    """Last-resort cleanup so a failing test never leaves its ``sleep`` behind."""
    try:
        with open("/proc/{}/cmdline".format(pid), "rb") as handle:
            if not handle.read().startswith(b"sleep\0"):
                return  # gone, and the pid may already belong to something else
        os.kill(pid, signal.SIGKILL)
    except OSError:  # already gone (ProcessLookupError) or /proc unavailable
        pass


if __name__ == "__main__":
    unittest.main()

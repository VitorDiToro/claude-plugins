"""qwen-local MCP server: JSON-RPC 2.0 over newline-delimited stdio.

This module provides:

- an extensible tool registry (:data:`TOOLS` plus :func:`register` / :func:`tool`)
  so other modules add tools without touching the dispatch logic;
- :func:`dispatch`, which turns one JSON-RPC request into one response
  (or ``None`` for notifications);
- :func:`format_result`, the plain-text result format of the tools that
  read material for the model;
- the tools :func:`qwen_status`, :func:`qwen_run` and :func:`qwen_read_files`,
  registered through that mechanism; and
- :func:`serve`, the stdio loop, which runs each ``tools/call`` in its own
  thread and honors ``notifications/cancelled``.

Run as a script, it first removes logs older than seven days from the
``.qwen-local/`` store (:meth:`store.Store.prune`), then serves.

Standard library only.
"""

import collections
import json
import os
import sys
import threading

import client
import config
import digest
import files
import prereqs
import run
import store
import writer

PROTOCOL_VERSION = "2025-06-18"
SERVER_INFO = {"name": "qwen-local", "version": "1.0.0"}

# JSON-RPC 2.0 error codes.
METHOD_NOT_FOUND = -32601
INVALID_PARAMS = -32602
INTERNAL_ERROR = -32603


# --------------------------------------------------------------------------- #
# Tool registry                                                               #
# --------------------------------------------------------------------------- #
class Tool:
    """A callable MCP tool with its advertised schema.

    A ``cancellable`` tool is called with an extra ``cancel`` keyword argument,
    a ``threading.Event`` set when the client cancels the call.
    """

    __slots__ = ("name", "schema", "fn", "description", "cancellable")

    def __init__(self, name, schema, fn, description="", cancellable=False):
        self.name = name
        self.schema = schema
        self.fn = fn
        self.description = description
        self.cancellable = cancellable


# Module-level registry other modules extend via register().
TOOLS = {}


def register(name, schema, fn, description="", cancellable=False):
    """Register a tool in :data:`TOOLS`. Returns ``fn`` for decorator use.

    A ``cancellable`` tool is called as ``fn(**arguments, cancel=<Event>)``.
    """
    TOOLS[name] = Tool(name, schema, fn, description, cancellable)
    return fn


def tool(name, schema, description="", cancellable=False):
    """Decorator form of :func:`register`."""

    def decorator(fn):
        register(name, schema, fn, description, cancellable)
        return fn

    return decorator


# --------------------------------------------------------------------------- #
# JSON-RPC helpers                                                            #
# --------------------------------------------------------------------------- #
def _result(req_id, result):
    return {"jsonrpc": "2.0", "id": req_id, "result": result}


def _error(req_id, code, message):
    return {"jsonrpc": "2.0", "id": req_id, "error": {"code": code, "message": message}}


def _tool_result(value):
    """Wrap a tool return value in an MCP ``tools/call`` result."""
    if isinstance(value, str):
        return {"content": [{"type": "text", "text": value}]}
    text = json.dumps(value, indent=2, ensure_ascii=False)
    return {"content": [{"type": "text", "text": text}], "structuredContent": value}


def dispatch(request, cancel=None):
    """Handle one JSON-RPC 2.0 request; return the response or ``None``.

    ``None`` is returned for notifications (requests without an ``id``) and for
    the ``notifications/initialized`` lifecycle message.

    ``cancel`` (a ``threading.Event``) is passed to a cancellable tool as its
    ``cancel`` argument; without one, the tool gets a fresh, never-set event.
    """
    method = request.get("method")
    req_id = request.get("id")
    is_notification = "id" not in request

    if method == "initialize":
        params = request.get("params")
        params = params if isinstance(params, dict) else {}
        protocol = params.get("protocolVersion") or PROTOCOL_VERSION
        return _result(
            req_id,
            {
                "protocolVersion": protocol,
                "capabilities": {"tools": {}},
                "serverInfo": SERVER_INFO,
            },
        )

    if method == "notifications/initialized":
        return None

    if method == "ping":
        return _result(req_id, {})

    if method == "tools/list":
        tools = [
            {"name": t.name, "description": t.description, "inputSchema": t.schema}
            for t in TOOLS.values()
        ]
        return _result(req_id, {"tools": tools})

    if method == "tools/call":
        params = request.get("params") or {}
        name = params.get("name")
        arguments = params.get("arguments") or {}
        entry = TOOLS.get(name)
        if entry is None:
            return _error(req_id, INVALID_PARAMS, f"Unknown tool: {name!r}")
        try:
            if entry.cancellable:
                if cancel is None:
                    cancel = threading.Event()
                value = entry.fn(**arguments, cancel=cancel)
            else:
                value = entry.fn(**arguments)
        except Exception as exc:  # report tool errors in-band, never crash the loop
            return _result(
                req_id,
                {
                    "content": [{"type": "text", "text": f"{type(exc).__name__}: {exc}"}],
                    "isError": True,
                },
            )
        return _result(req_id, _tool_result(value))

    if is_notification:
        return None
    return _error(req_id, METHOD_NOT_FOUND, f"Method not found: {method!r}")


# --------------------------------------------------------------------------- #
# Tool: qwen_status                                                           #
# --------------------------------------------------------------------------- #
SERVE_HINT = (
    "The local model server is not reachable. Start it with "
    "~/Work/llm-local/scripts/serve.sh, then retry."
)

QWEN_STATUS_SCHEMA = {
    "type": "object",
    "properties": {},
    "additionalProperties": False,
}

QWEN_STATUS_DESCRIPTION = (
    "Report whether the local model server is reachable, the model and its "
    "context size, and which document-conversion tools are installed or missing "
    "(with the package to install). Call it when a qwen-local tool reports the "
    "model as unavailable."
)


def _prereqs():
    """``prereqs.check()``, with pandoc's version and whether it can run sandboxed."""
    report = prereqs.check()
    for entry in report:
        if entry["binary"] == "pandoc":
            entry.update(files.pandoc_status())
    return report


def qwen_status():
    """Return a status snapshot of the local model server and the prerequisites."""
    cfg = config.load()
    result = {
        "up": False,
        "base_url": cfg.base_url,
        "model": cfg.model,
        "prereqs": _prereqs(),
    }

    try:
        result["context"] = client.context_size(cfg.base_url)
        result["up"] = True
    except ConnectionError:
        result["hint"] = SERVE_HINT

    return result


register("qwen_status", QWEN_STATUS_SCHEMA, qwen_status, QWEN_STATUS_DESCRIPTION)


# --------------------------------------------------------------------------- #
# Result format                                                               #
# --------------------------------------------------------------------------- #
VERIFY_LINE = (
    "Read by the local model — verify the cited lines in the log before acting on them."
)
# transformar output cites no lines.
TRANSFORM_VERIFY_LINE = (
    "Written by the local model — spot-check a few passages of the written files before "
    "relying on them."
)


def _header_value(value):
    """``value`` as text; quoted as a JSON string when it is empty or has spaces or quotes."""
    text = str(value)
    if not text or any(char.isspace() or char == '"' for char in text):
        return json.dumps(text, ensure_ascii=False)
    return text


def format_result(header, body, verify=VERIFY_LINE):
    """Return a tool result: a ``[qwen-local] key=value ...`` line, then ``body``.

    The pairs keep ``header``'s order, and keys whose value is ``None`` are
    left out. When ``header["source"]`` is ``"local-model"``, a second line,
    ``verify``, says the answer is the local model's work, to be checked. A
    blank line separates the header from ``body``.
    """
    pairs = " ".join(
        "{}={}".format(key, _header_value(value))
        for key, value in header.items()
        if value is not None
    )
    lines = ["[qwen-local] " + pairs]
    if header.get("source") == "local-model":
        lines.append(verify)
    return "\n".join(lines) + "\n\n" + body


# --------------------------------------------------------------------------- #
# Tool: qwen_run                                                              #
# --------------------------------------------------------------------------- #
# With the model down, outputs up to this many characters come back whole, as
# Bash would return them; longer ones come back as their first OFFLINE_PREVIEW
# characters and the log path.
OFFLINE_INLINE_MAX = 30_000
OFFLINE_PREVIEW = 2_000
# Longest time limit a call may ask for, in seconds.
CMD_TIMEOUT_MAX = 3_600

MODEL_DOWN_MESSAGE = (
    "The local model is unavailable: continue without qwen-local (use Bash/Read). "
    "Do not rerun this command; its full output is in the log."
)

# The model is up but answered nothing (often: thinking used the whole output
# budget). The output comes back as with the model down, but the plugin stays usable.
EMPTY_REPLY_MESSAGE = (
    "The local model returned an empty answer (often because its reasoning used the whole "
    "output budget); qwen-local is still available. Do not rerun this command: to ask again, "
    "pass its log to qwen_read_files with think=false or a narrower instruction."
)

RUN_TOO_LARGE_ADVICE = (
    "Narrow the command (for example, filter it with grep), or ask about part of the log "
    "(for example, grep or sed -n on it). The full output is in {}"
)

QWEN_RUN_SCHEMA = {
    "type": "object",
    "properties": {
        "command": {
            "type": "string",
            "description": "The bash command line to run (pipes, && and redirections work).",
        },
        "instruction": {
            "type": "string",
            "description": (
                "What to get from the output: a question to answer, or what to "
                "extract, list or summarize."
            ),
        },
        "cwd": {
            "type": "string",
            "description": "Folder to run the command in. Defaults to the project root.",
        },
        "timeout_s": {
            "type": "integer",
            "description": (
                "Time limit in seconds, at most 3600 (default: QWEN_LOCAL_CMD_TIMEOUT, "
                "600 unless set). When it runs out, the command's processes are ended "
                "and the output so far is used."
            ),
        },
        "think": {
            "type": "boolean",
            "description": "Turn on the local model's reasoning mode, for tasks that need analysis.",
            "default": False,
        },
        "output_path": {
            "type": "string",
            "description": (
                "Write the answer to this file instead of returning it; only its size "
                "and a short sample come back. A relative path is taken from the "
                "project root."
            ),
        },
        "overwrite": {
            "type": "boolean",
            "description": "Replace output_path if it already exists.",
            "default": False,
        },
    },
    "required": ["command", "instruction"],
    "additionalProperties": False,
}

QWEN_RUN_DESCRIPTION = (
    "Run a shell command and get back only what you asked about its output, read by "
    "a local model, instead of the full output. Prefer this over Bash when the output "
    "is likely long (test suites, builds, logs, journalctl, docker logs, large "
    "searches) and you are looking for something specific. Small outputs come back "
    "as-is. The full output is saved to a log you can open to check the cited lines. "
    "Runs in bash with the user's ~/.bashrc: put venv activation and exports in the "
    "command itself; `cwd` defaults to the project root. With output_path, the result "
    "is written to that file instead of returned. If the local model is unavailable, "
    "the raw output is returned as Bash would; do not rerun the command."
)


def _command_timeout(timeout_s, default):
    """The time limit to use: ``timeout_s`` (or ``default``) clamped to [1, CMD_TIMEOUT_MAX]."""
    value = default if timeout_s is None else int(timeout_s)
    return min(max(value, 1), CMD_TIMEOUT_MAX)


def _command_cwd(cwd):
    """The folder to run in, as an absolute path; the server's own folder by default.

    Raises ``FileNotFoundError`` or ``NotADirectoryError`` naming the ``cwd``.
    """
    if not cwd:
        return os.getcwd()
    path = os.path.abspath(os.path.expanduser(cwd))
    if not os.path.exists(path):
        raise FileNotFoundError("cwd does not exist: {}".format(path))
    if not os.path.isdir(path):
        raise NotADirectoryError("cwd is not a directory: {}".format(path))
    return path


def _exit_label(result):
    """``timeout``, ``cancelled`` or the exit code, with death by signal ``n`` as ``128+n``."""
    if result.timed_out:
        return "timeout"
    if result.cancelled:
        return "cancelled"
    code = result.exit_code
    return 128 - code if code < 0 else code


def _nothing_written(target):
    return " Nothing was written to {}.".format(target) if target else ""


def _model_down_body(output, log, target, message=MODEL_DOWN_MESSAGE):
    """What Bash would have returned, behind ``message`` (by default: the model is unavailable)."""
    message += _nothing_written(target)
    if len(output) <= OFFLINE_INLINE_MAX:
        return message + "\n\n" + output
    preview = output[:OFFLINE_PREVIEW]
    if not preview.endswith("\n"):
        preview += "\n"
    return "{}\n\n{}[qwen-local: the first {} of {} characters; the full output is in {}]".format(
        message, preview, OFFLINE_PREVIEW, len(output), log
    )


def _too_large_body(subject, exc, part_tokens, cfg, target, advice):
    """Why ``subject`` was not read (``exc`` is a ``digest.TooLarge``), then ``advice``."""
    return (
        "{} is too large for the local model: it comes to ~{} estimated tokens, which would "
        "take {} parts of ~{}K tokens, more than the {} allowed (QWEN_LOCAL_MAX_PARTS).{} {}"
    ).format(
        subject,
        exc.est_tokens,
        exc.parts_needed,
        part_tokens // 1000,
        max(cfg.max_parts, 1),
        _nothing_written(target),
        advice,
    )


def _over_bound_body(what, cfg, target, advice):
    """``what`` was too large to even measure (over ``digest.char_bound``), then ``advice``."""
    return (
        "{} At most {:,} characters can be read ({} parts of ~{}K tokens at {} characters per "
        "token, QWEN_LOCAL_MAX_PARTS), so nothing was sent to the local model.{} {}"
    ).format(
        what,
        digest.char_bound(cfg),
        max(cfg.max_parts, 1),
        digest.CONSOLIDATE_PART_TOKENS // 1000,
        digest.BOUND_CHARS_PER_TOKEN,
        _nothing_written(target),
        advice,
    )


def _written_body(written, text):
    return (
        "Wrote {} lines ({} characters) to {}. The content was generated by the local "
        "model and has not been reviewed. It begins:\n\n{}"
    ).format(written["lines"], written["chars"], written["path"], writer.sample(text))


def _answer_body(text, target, header, notes):
    """The model's answer ``text``, or, with a ``target``, what was written there.

    On writing, ``header["written"]`` gets the path. A write that fails keeps
    the answer: it comes back inline, with a ``write-failed`` note.
    """
    if target is None:
        return text
    try:
        written = writer.write_text(target, text)
    except OSError as exc:  # keep the answer rather than lose the whole run
        notes.append("write-failed: {}".format(exc))
        return text
    header["written"] = written["path"]
    return _written_body(written, text)


def qwen_run(command, instruction, cwd=None, timeout_s=None, think=False, output_path=None,
             overwrite=False, cancel=None):
    """Run ``command`` and return the local model's answer to ``instruction`` about its output.

    The cleaned output is saved whole to a log in the store. An empty or small
    output (at most ``QWEN_LOCAL_RAW_MAX`` characters, without ``output_path``)
    comes back as it is. Otherwise the model reads it; with ``output_path``
    its answer goes to that file (checked before the command runs) and only a
    sample comes back. Without ``output_path``, an answer at least as long as
    an output of up to ``OFFLINE_INLINE_MAX`` characters gives way to the
    output itself. With the model unavailable, the output comes back as Bash
    would return it; material needing more than ``QWEN_LOCAL_MAX_PARTS`` parts
    (or over ``digest.char_bound``) is not read. Every run is recorded in
    ``runs.jsonl``.
    """
    cfg = config.load()
    timeout_s = _command_timeout(timeout_s, cfg.cmd_timeout)
    cwd = _command_cwd(cwd)
    target = writer.check_target(output_path, overwrite=overwrite) if output_path else None
    runs = store.Store(cfg.runs_dir)
    runs.ensure()

    result = run.execute(command, cwd=cwd, timeout_s=timeout_s, cancel=cancel)
    output = result.output
    log = runs.write_log(runs.new_id(), output)
    header = {
        "exit": _exit_label(result),
        "source": "raw",
        "log": log,
        "lines": writer.count_lines(output),
        "chars": len(output),
        "tokens~": files.estimate_tokens(output),
        "parts": None,
        "written": None,
        "note": None,
    }
    notes = ["output-truncated-64MiB"] if result.truncated else []

    if result.cancelled:
        header["source"], body = "none", "Cancelled."
        notes.append("cancelled")
    elif not output:
        body = "(no output)" + _nothing_written(target)
    elif len(output) <= max(cfg.raw_max, 0) and target is None:
        body = output
    elif len(output) > digest.char_bound(cfg):  # too large without numbering or measuring it
        header["source"] = "none"
        notes.append("too-large")
        body = _over_bound_body(
            "The output is too large for the local model: {:,} characters.".format(len(output)),
            cfg, target, RUN_TOO_LARGE_ADVICE.format(log),
        )
    else:
        try:
            answer = digest.consolidate(
                output, instruction, cfg=cfg, think=think, long_output=target is not None,
                cancel=cancel,
            )
        except digest.EmptyReply:
            notes.append("local-model-empty-reply")
            body = _model_down_body(output, log, target, EMPTY_REPLY_MESSAGE)
        except digest.ModelUnavailable:
            notes.append("local-model-unavailable")
            body = _model_down_body(output, log, target)
        except digest.TooLarge as exc:
            header["source"] = "none"
            notes.append("too-large")
            body = _too_large_body(
                "The output (with its lines numbered)", exc, digest.CONSOLIDATE_PART_TOKENS,
                cfg, target, RUN_TOO_LARGE_ADVICE.format(log),
            )
        except digest.Cancelled:
            header["source"], body = "none", "Cancelled."
            notes.append("cancelled")
        else:
            if target is None and len(output) <= OFFLINE_INLINE_MAX \
                    and len(answer["text"]) >= len(output):
                notes.append("answer-not-shorter")  # the output itself costs Claude less
                body = output
            else:
                header["source"], header["parts"] = "local-model", answer["parts"]
                notes.extend(answer["warnings"])
                body = _answer_body(answer["text"], target, header, notes)
    header["note"] = "; ".join(notes) or None

    runs.append_run({
        "tool": "qwen_run",
        "command": command,
        "cwd": cwd,
        "timeout_s": timeout_s,
        "exit": header["exit"],
        "duration_s": round(result.duration_s, 3),
        "chars": len(output),
        "parts": header["parts"],
        "source": header["source"],
        "note": header["note"],
        "log": log,
        "output_path": target,
    })
    return format_result(header, body)


register(
    "qwen_run",
    QWEN_RUN_SCHEMA,
    qwen_run,
    QWEN_RUN_DESCRIPTION,
    cancellable=True,
)


# --------------------------------------------------------------------------- #
# Tool: qwen_read_files                                                       #
# --------------------------------------------------------------------------- #
MODES = ("consolidar", "transformar")

FILES_DOWN_MESSAGE = (
    "The local model is unavailable: continue without qwen-local and read the files "
    "normally (use Read)."
)

FILES_EMPTY_MESSAGE = (
    "The local model returned an empty answer (often because its reasoning used the whole "
    "output budget); qwen-local is still available. Retry with think=false or a narrower "
    "instruction, or read the files normally (use Read)."
)

FILES_TOO_LARGE_ADVICE = (
    "Point at fewer files, or ask about part of the material (for example, a narrower glob, "
    "or one section of the log cut out with sed -n). The converted text, with a header per "
    "file, is in {}"
)

FILES_OVER_BOUND_ADVICE = (
    "Nothing was saved to a log. Point at fewer or smaller files (split a large one), or "
    "ask about one part of a file with qwen_run (for example, grep or sed -n on it)."
)

TRANSFORM_TOO_LARGE_ADVICE = (
    "Point at fewer or smaller files (for example, split this one and transform the pieces "
    "in separate calls). The converted text is in {}"
)

# What the files left undone in ``transformar`` are listed under, by why it stopped.
TRANSFORM_STOPPED = {
    "local-model-unavailable": (
        "Not written: the local model became unavailable, and nothing partial was written. "
        "Continue without qwen-local for these (read them normally):"
    ),
    "local-model-empty-reply": (
        "Not written: the local model returned an empty answer for the first of these (often "
        "because its reasoning used the whole output budget), and nothing partial was written. "
        "qwen-local is still available: transform these again with think=false or in smaller "
        "pieces:"
    ),
    "cancelled": "Not written (cancelled):",
    "too-large": (
        "Not written: the first of these turned out too large for the local model, even in "
        "QWEN_LOCAL_MAX_PARTS parts, so the run stopped there and nothing partial was written. "
        "Split that file, then transform these in another call:"
    ),
}

QWEN_READ_FILES_SCHEMA = {
    "type": "object",
    "properties": {
        "paths": {
            "type": "array",
            "items": {"type": "string"},
            "description": (
                "Files, folders (read recursively, skipping .git, node_modules, .venv, "
                "__pycache__, .qwen-local and binary files) and globs such as docs/**/*.md. "
                "A relative path is taken from the project root."
            ),
        },
        "instruction": {
            "type": "string",
            "description": (
                "What to get from the material: a question to answer, or what to extract, "
                "list or summarize. In mode 'transformar', the rewrite to apply (for "
                "example, 'translate into English')."
            ),
        },
        "think": {
            "type": "boolean",
            "description": "Turn on the local model's reasoning mode, for tasks that need analysis.",
            "default": False,
        },
        "output_path": {
            "type": "string",
            "description": (
                "Write the result here instead of returning it; only sizes and a short "
                "sample come back. Required in mode 'transformar', where it is a folder when "
                "the input is a folder, a glob or several files (each input file is written "
                "at the same relative path under it). A relative path is taken from the "
                "project root."
            ),
        },
        "mode": {
            "type": "string",
            "enum": list(MODES),
            "description": (
                "'consolidar' (default): one answer from all the material. 'transformar': "
                "rewrite the material piece by piece (translate, reformat), to output_path."
            ),
            "default": "consolidar",
        },
        "overwrite": {
            "type": "boolean",
            "description": "Replace output files that already exist.",
            "default": False,
        },
    },
    "required": ["paths", "instruction"],
    "additionalProperties": False,
}

QWEN_READ_FILES_DESCRIPTION = (
    "Have a local model read local files, folders or globs (text, Markdown, LaTeX, logs, PDF, "
    "docx/odt/epub/html/rst, .gz/.xz/.bz2) and return only what the instruction asks — extract "
    "specific points, answer a question, summarize selected sections — without loading the "
    "content into your context. Do not Read a long document before delegating. With "
    "output_path the result is written to a file; mode 'transformar' rewrites the material "
    "piece by piece (e.g. translation), and a folder input maps to one output file per input. "
    "To ask a follow-up about an earlier qwen-local result, pass its log from .qwen-local/out. "
    "Sensitive paths (~/.ssh, .env, keys) are refused."
)


# A result lists at most this many files one per line; the full list goes to
# the call's line in runs.jsonl.
LISTED_FILES = 50
# The files not read are grouped by reason, with at most this many reasons and
# this many example paths in all.
SKIPPED_EXAMPLES = 10
REASON_CHARS = 200


def _size_line(path, lines, chars):
    return "- {}: {} lines, {} characters".format(path, lines, chars)


def _full_list(runs, key):
    return "the full list is in {} (key \"{}\" of this call's line)".format(runs.runs_path, key)


def _capped(lines, runs, key):
    """``lines`` up to :data:`LISTED_FILES`, then how many more there are and where."""
    if len(lines) <= LISTED_FILES:
        return list(lines)
    return lines[:LISTED_FILES] + ["- … and {} more; {}".format(
        len(lines) - LISTED_FILES, _full_list(runs, key)
    )]


def _files_down_body(docs, target, runs, message=FILES_DOWN_MESSAGE):
    """``message``, then the files to read instead, with their sizes but not their content."""
    listing = "\n".join(_capped(
        [_size_line(doc.path, writer.count_lines(doc.text), len(doc.text)) for doc in docs],
        runs, "files",
    ))
    return message + _nothing_written(target) + "\n\n" + listing


def _examples(groups, limit):
    """Up to ``limit`` items of the lists ``groups``, taken in turn: each list gets one first."""
    picked = [[] for _ in groups]
    depth = 0
    while limit > 0 and any(depth < len(group) for group in groups):
        for chosen, group in zip(picked, groups):
            if limit > 0 and depth < len(group):
                chosen.append(group[depth])
                limit -= 1
        depth += 1
    return picked


def _files_count(n):
    return "{} file{}".format(n, "" if n == 1 else "s")


def _with_skipped(body, skipped, runs):
    """``body``, then the files that could not be read, grouped by reason, when there are any.

    At most :data:`SKIPPED_EXAMPLES` reasons and example paths are shown; the
    full list is in the call's ``runs.jsonl`` line (key ``skipped``).
    """
    if not skipped:
        return body
    by_reason = {}
    for path, reason in skipped:
        by_reason.setdefault(reason, []).append(path)
    reasons = sorted(by_reason, key=lambda reason: (-len(by_reason[reason]), reason))
    shown = reasons[:SKIPPED_EXAMPLES]
    picked = _examples([by_reason[reason] for reason in shown], SKIPPED_EXAMPLES)
    lines = ["[qwen-local] Not read ({}):".format(_files_count(len(skipped)))]
    for reason, examples in zip(shown, picked):
        paths = by_reason[reason]
        if len(reason) > REASON_CHARS:
            reason = reason[: REASON_CHARS - 1] + "…"
        if len(examples) == len(paths):
            lines.append("- {}: {}: {}".format(reason, _files_count(len(paths)), ", ".join(paths)))
        else:
            lines.append("- {}: {}, e.g. {}, …".format(
                reason, _files_count(len(paths)), ", ".join(examples)
            ))
    others = sum(len(by_reason[reason]) for reason in reasons[SKIPPED_EXAMPLES:])
    if others:
        other_reasons = len(reasons) - SKIPPED_EXAMPLES
        lines.append("- {} more file{}, for {} other reason{}".format(
            others, "" if others == 1 else "s", other_reasons, "" if other_reasons == 1 else "s"
        ))
    if sum(map(len, picked)) < len(skipped):
        lines.append("The " + _full_list(runs, "skipped") + ".")
    return body.rstrip("\n") + "\n\n" + "\n".join(lines)


def _transform_folder(paths, output_path):
    """The folder ``transformar`` writes to (absolute), or ``None`` when it writes one file.

    One file is written for a single input file, unless ``output_path`` is a
    folder or ends in ``/``.
    """
    folder = os.path.abspath(os.path.expanduser(output_path))
    one_file = len(paths) == 1 and os.path.isfile(os.path.expanduser(paths[0]))
    if one_file and not os.path.isdir(folder) and not output_path.endswith(("/", os.sep)):
        return None
    return folder


def _plan_targets(paths, docs, mode, output_path, overwrite):
    """Check, before any model call, where the result goes; return ``(target, per_doc)``.

    In ``consolidar``, ``target`` is the output file and ``per_doc`` is
    ``None``. In ``transformar``, ``per_doc`` has each doc's output file: for
    a single input file, ``output_path`` itself (see :func:`_transform_folder`);
    otherwise the doc's place under the folder ``output_path``, which is then
    ``target``. A target that is one of the files read (``docs``, compared
    after resolving links) is refused, overwrite or not. Raises
    ``writer.WriteRefused``, or ``ValueError`` when two docs would go to the
    same file.
    """
    inputs = {os.path.realpath(doc.path) for doc in docs}

    def check(path):
        target = os.path.abspath(os.path.expanduser(path))
        if os.path.realpath(target) in inputs:
            raise writer.WriteRefused(
                "{} is also one of the files read; choose an output_path outside the input "
                "files and folders".format(target)
            )
        return writer.check_target(target, overwrite=overwrite)

    if mode == "consolidar":
        return check(output_path), None
    folder = _transform_folder(paths, output_path)
    if folder is None:
        target = check(output_path)
        return target, [target]
    per_doc = []
    sources = {}
    for doc in docs:
        target = check(writer.mirror_path(doc.path, doc.base, folder))
        if target in sources:
            raise ValueError("{} and {} would both be written to {}".format(
                sources[target], doc.path, target
            ))
        sources[target] = doc.path
        per_doc.append(target)
    return folder, per_doc


def _too_large_doc(docs, cfg):
    """The first doc ``digest.transform`` would refuse, as ``(doc, TooLarge)``; else ``None``.

    Measured by digest itself, as the transform will measure it. With the
    model server unreachable, ``None``: the transform then finds it down.
    """
    for doc in docs:
        if not doc.text.strip():
            continue  # written as it is, without the model
        try:
            digest.check_transform(doc.text, cfg=cfg)
        except digest.TooLarge as exc:
            return doc, exc
        except digest.ModelUnavailable:
            return None
    return None


def _keep_unwritten(exc, text, runs):
    """The reason a file could not be written, and where its text was kept instead."""
    reason = "write-failed: {}".format(exc)
    try:
        return "{}; the text is in {}".format(reason, runs.write_log(runs.new_id(), text))
    except OSError:
        return reason


def _transform_docs(docs, per_doc, instruction, *, cfg, think, cancel, runs):
    """Transform each doc and write it to its file as soon as it is done.

    The first model failure or cancellation stops the run: the files already
    written stay, and nothing partial is written. A file that cannot be
    written does not stop the others; its text is kept in the store instead.
    An empty doc is written as it is, without asking the model.

    Returns a dict: ``written`` (``writer.write_text`` results), ``failed``
    (``(target, reason)``), ``pending`` (``(doc path, target)`` not done),
    ``stop`` (``None``, ``"local-model-unavailable"``, ``"local-model-empty-reply"``,
    ``"cancelled"`` or ``"too-large"``, with ``too_large`` the ``(doc, TooLarge)``), ``parts``,
    ``warnings`` and ``first`` (the first written text, for the sample).
    """
    done = dict(written=[], failed=[], pending=[], stop=None, too_large=None, parts=0,
                warnings=[], first=None)
    for index, (doc, target) in enumerate(zip(docs, per_doc)):
        result = {"text": doc.text, "parts": 0, "warnings": []}
        try:
            if doc.text.strip():
                result = digest.transform(
                    doc.text, instruction, cfg=cfg, think=think, cancel=cancel
                )
        except digest.EmptyReply:
            done["stop"] = "local-model-empty-reply"
        except digest.ModelUnavailable:
            done["stop"] = "local-model-unavailable"
        except digest.Cancelled:
            done["stop"] = "cancelled"
        except digest.TooLarge as exc:  # parts the server refused, split beyond the limit
            done["stop"], done["too_large"] = "too-large", (doc, exc)
        if done["stop"]:
            done["pending"] = [(d.path, t) for d, t in zip(docs[index:], per_doc[index:])]
            break
        done["parts"] += result["parts"]
        done["warnings"] += ["{}: {}".format(doc.path, w) for w in result["warnings"]]
        try:
            done["written"].append(writer.write_text(target, result["text"]))
        except OSError as exc:
            done["failed"].append((target, _keep_unwritten(exc, result["text"], runs)))
            continue
        if done["first"] is None:
            done["first"] = result["text"]
    return done


def _transform_body(done, runs):
    """What ``_transform_docs`` wrote, failed to write and left undone, with a sample.

    Each list shows at most :data:`LISTED_FILES` files; the full lists are in
    the call's ``runs.jsonl`` line.
    """
    written, failed, pending = done["written"], done["failed"], done["pending"]
    total = len(written) + len(failed) + len(pending)
    if total == 1 and written:
        return _written_body(written[0], done["first"])
    count = str(total) if len(written) == total else "{} of {}".format(len(written), total)
    lines = ["Wrote {} files. The content was generated by the local model and has not been "
             "reviewed.".format(count)]
    lines += _capped([_size_line(w["path"], w["lines"], w["chars"]) for w in written],
                     runs, "written")
    if failed:
        lines.append("Could not be written:")
        lines += _capped(["- {}: {}".format(path, reason) for path, reason in failed],
                         runs, "failed")
    if pending:
        lines.append(TRANSFORM_STOPPED[done["stop"]])
        lines += _capped(["- {} (to {})".format(path, target) for path, target in pending],
                         runs, "pending")
    if done["first"] is not None:
        lines.append("\nThe first file begins:\n\n" + writer.sample(done["first"]))
    return "\n".join(lines)


def _read_files_stopped(paths, mode, output_path, exc, cfg, runs):
    """The result of a call stopped while reading its files: too large, or cancelled."""
    if isinstance(exc, files.Cancelled):
        note, body = "cancelled", "Cancelled."
    else:
        note = "too-large"
        target = os.path.abspath(os.path.expanduser(output_path)) if output_path else None
        body = _over_bound_body(
            "The material is too large for the local model: {}.".format(exc), cfg, target,
            FILES_OVER_BOUND_ADVICE,
        )
    runs.append_run({
        "tool": "qwen_read_files",
        "paths": list(paths),
        "mode": mode,
        "chars": None,
        "parts": None,
        "source": "none",
        "note": note,
        "log": None,
        "output_path": None,
        "written": [],
    })
    return format_result({"source": "none", "note": note}, body)


def qwen_read_files(paths, instruction, think=False, output_path=None, mode="consolidar",
                    overwrite=False, cancel=None):
    """Have the local model read ``paths`` and do ``instruction``; return the result text.

    The files are expanded and converted (:func:`files.load`) and their text
    is saved to one log in the store, a header per file. With ``output_path``,
    every destination is checked before any model call. ``consolidar`` gives
    one answer from all the material (written to ``output_path`` when given);
    ``transformar`` rewrites each file to its own output file, written as soon
    as it is done. With the model unavailable before anything was written, the
    files come back as a list to read normally, without content. Files that
    could not be read are always listed. Material over ``digest.char_bound``
    is refused while it is being read, before any of it is saved or sent.
    Every call that gets as far as reading is recorded in ``runs.jsonl``.
    """
    if isinstance(paths, str):
        paths = [paths]
    if not paths:
        raise ValueError("paths is empty: name at least one file, folder or glob")
    if mode not in MODES:
        raise ValueError("mode must be 'consolidar' or 'transformar', not {!r}".format(mode))
    if mode == "transformar" and not output_path:
        raise ValueError(
            "mode 'transformar' needs output_path: the file, or the folder, to write to"
        )
    cfg = config.load()
    runs = store.Store(cfg.runs_dir)
    # A rerun into an output folder inside the input must not read its own earlier output.
    folder = _transform_folder(paths, output_path) if mode == "transformar" else None
    try:
        loaded = files.load(
            paths, exclude=(os.path.realpath(folder),) if folder else (),
            max_chars=digest.char_bound(cfg), cancel=cancel,
        )
    except (files.TooLarge, files.Cancelled) as exc:
        return _read_files_stopped(paths, mode, output_path, exc, cfg, runs)
    docs = loaded.docs
    target, per_doc = None, None
    if docs and output_path:
        target, per_doc = _plan_targets(paths, docs, mode, output_path, overwrite)

    material = files.bundle(docs)
    log = runs.write_log(runs.new_id(), material) if docs else None
    header = {
        "source": "none",
        "log": log,
        "files": len(docs),
        "lines": writer.count_lines(material),
        "chars": len(material),
        "tokens~": files.estimate_tokens(material),
        "parts": None,
        "written": None,
        "note": None,
    }
    notes = []
    written, failed, pending = [], [], []
    oversized = _too_large_doc(docs, cfg) if mode == "transformar" else None

    if not docs:
        notes.append("nothing-read")
        body = "No file could be read, so nothing was sent to the local model."
    elif mode == "consolidar":
        try:
            answer = digest.consolidate(
                material, instruction, cfg=cfg, think=think, long_output=target is not None,
                cancel=cancel,
            )
        except digest.EmptyReply:
            notes.append("local-model-empty-reply")
            body = _files_down_body(docs, target, runs, FILES_EMPTY_MESSAGE)
        except digest.ModelUnavailable:
            notes.append("local-model-unavailable")
            body = _files_down_body(docs, target, runs)
        except digest.TooLarge as exc:
            notes.append("too-large")
            body = _too_large_body(
                "The material (with its lines numbered)", exc, digest.CONSOLIDATE_PART_TOKENS,
                cfg, target, FILES_TOO_LARGE_ADVICE.format(log),
            )
        except digest.Cancelled:
            notes.append("cancelled")
            body = "Cancelled."
        else:
            header["source"], header["parts"] = "local-model", answer["parts"]
            notes.extend(answer["warnings"])
            body = _answer_body(answer["text"], target, header, notes)
            written = [header["written"]] if header["written"] else []
    elif oversized:
        doc, exc = oversized
        notes.append("too-large")
        body = _too_large_body(
            doc.path, exc, digest.TRANSFORM_PART_TOKENS, cfg, target,
            TRANSFORM_TOO_LARGE_ADVICE.format(log),
        )
    else:
        done = _transform_docs(
            docs, per_doc, instruction, cfg=cfg, think=think, cancel=cancel, runs=runs
        )
        written = [w["path"] for w in done["written"]]
        failed = [path for path, _ in done["failed"]]
        pending = [path for path, _ in done["pending"]]
        notes.extend(done["warnings"])
        if done["failed"]:
            notes.append("write-failed")
        if done["stop"]:
            notes.append(done["stop"])
        if done["written"] or done["failed"]:
            header["source"], header["parts"] = "local-model", done["parts"]
            header["written"] = target if written else None
            body = _transform_body(done, runs)
        elif done["stop"] == "cancelled":
            body = "Cancelled."
        elif done["stop"] == "too-large":
            doc, exc = done["too_large"]
            body = _too_large_body(
                doc.path, exc, digest.TRANSFORM_PART_TOKENS, cfg, target,
                TRANSFORM_TOO_LARGE_ADVICE.format(log),
            )
        elif done["stop"] == "local-model-empty-reply":
            body = _files_down_body(docs, target, runs, FILES_EMPTY_MESSAGE)
        else:
            body = _files_down_body(docs, target, runs)
    body = _with_skipped(body, loaded.skipped, runs)
    header["note"] = "; ".join(notes) or None

    runs.append_run({
        "tool": "qwen_read_files",
        "paths": list(paths),
        "mode": mode,
        "chars": len(material),
        "parts": header["parts"],
        "source": header["source"],
        "note": header["note"],
        "log": log,
        "output_path": target,
        "written": written,
        "failed": failed,
        "pending": pending,
        "files": [doc.path for doc in docs],
        "skipped": [list(pair) for pair in loaded.skipped],
    })
    verify = VERIFY_LINE if mode == "consolidar" else TRANSFORM_VERIFY_LINE
    return format_result(header, body, verify)


register(
    "qwen_read_files",
    QWEN_READ_FILES_SCHEMA,
    qwen_read_files,
    QWEN_READ_FILES_DESCRIPTION,
    cancellable=True,
)


# --------------------------------------------------------------------------- #
# stdio transport                                                            #
# --------------------------------------------------------------------------- #
# One in-flight ``tools/call``: its JSON-RPC id, its cancel event, its worker.
_Call = collections.namedtuple("_Call", "request_id cancel worker")


def serve(stdin=None, stdout=None):
    """Run the newline-delimited JSON-RPC loop over stdio until EOF.

    Each ``tools/call`` runs in its own daemon worker thread, so the loop keeps
    reading while a call is in progress; every other message is handled inline.
    Writes to ``stdout`` are serialized with a lock. Each call gets a
    ``threading.Event``: a ``notifications/cancelled`` naming the call's id
    (``params.requestId``) sets it, and the call's response is then never
    written. At EOF every in-flight event is set and the workers are waited
    for before returning.
    """
    stdin = sys.stdin if stdin is None else stdin
    stdout = sys.stdout if stdout is None else stdout
    write_lock = threading.Lock()
    inflight = []  # _Call entries; only this (reading) thread touches the list

    def write(response):
        with write_lock:
            stdout.write(json.dumps(response) + "\n")
            stdout.flush()

    def work(request, cancel):
        try:
            response = dispatch(request, cancel=cancel)
        except Exception as exc:  # e.g. malformed params: answer, never leave the client waiting
            response = _error(request.get("id"), INTERNAL_ERROR, f"{type(exc).__name__}: {exc}")
        if response is not None and not cancel.is_set():
            write(response)

    try:
        for line in stdin:
            line = line.strip()
            if not line:
                continue
            try:
                request = json.loads(line)
            except json.JSONDecodeError:
                continue
            if not isinstance(request, dict):
                continue

            method = request.get("method")
            if method == "tools/call":
                inflight[:] = [call for call in inflight if call.worker.is_alive()]
                cancel = threading.Event()
                worker = threading.Thread(target=work, args=(request, cancel), daemon=True)
                inflight.append(_Call(request.get("id"), cancel, worker))
                worker.start()
            elif method == "notifications/cancelled":
                params = request.get("params")
                target = params.get("requestId") if isinstance(params, dict) else None
                for call in inflight:
                    if target is not None and call.request_id == target:
                        call.cancel.set()
            else:
                try:
                    response = dispatch(request)
                except Exception as exc:  # a malformed message must not end the loop
                    response = None
                    if "id" in request:
                        response = _error(request.get("id"), INTERNAL_ERROR,
                                          f"{type(exc).__name__}: {exc}")
                if response is not None:
                    write(response)
    finally:
        for call in inflight:
            call.cancel.set()
        for call in inflight:
            call.worker.join()


if __name__ == "__main__":
    store.Store(config.load().runs_dir).prune()
    serve()

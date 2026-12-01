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
        params = request.get("params") or {}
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


def qwen_status():
    """Return a status snapshot of the local model server and the prerequisites."""
    cfg = config.load()
    result = {
        "up": False,
        "base_url": cfg.base_url,
        "model": cfg.model,
        "prereqs": prereqs.check(),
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


def _header_value(value):
    """``value`` as text; quoted as a JSON string when it is empty or has spaces or quotes."""
    text = str(value)
    if not text or any(char.isspace() or char == '"' for char in text):
        return json.dumps(text, ensure_ascii=False)
    return text


def format_result(header, body):
    """Return a tool result: a ``[qwen-local] key=value ...`` line, then ``body``.

    The pairs keep ``header``'s order, and keys whose value is ``None`` are
    left out. When ``header["source"]`` is ``"local-model"``, a second line
    says the answer is the local model's reading, to be verified. A blank
    line separates the header from ``body``.
    """
    pairs = " ".join(
        "{}={}".format(key, _header_value(value))
        for key, value in header.items()
        if value is not None
    )
    lines = ["[qwen-local] " + pairs]
    if header.get("source") == "local-model":
        lines.append(VERIFY_LINE)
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


def _model_down_body(output, log, target):
    """What Bash would have returned, behind a note that the local model is unavailable."""
    message = MODEL_DOWN_MESSAGE + _nothing_written(target)
    if len(output) <= OFFLINE_INLINE_MAX:
        return message + "\n\n" + output
    preview = output[:OFFLINE_PREVIEW]
    if not preview.endswith("\n"):
        preview += "\n"
    return "{}\n\n{}[qwen-local: the first {} of {} characters; the full output is in {}]".format(
        message, preview, OFFLINE_PREVIEW, len(output), log
    )


def _too_large_body(exc, cfg, log, target):
    return (
        "The output is too large for the local model: with its lines numbered it comes to "
        "~{} estimated tokens, which would take {} parts of ~{}K tokens, more than the {} "
        "allowed (QWEN_LOCAL_MAX_PARTS).{} Narrow the command (for example, filter it with "
        "grep), or ask about part of the log (for example, grep or sed -n on it). The full "
        "output is in {}"
    ).format(
        exc.est_tokens,
        exc.parts_needed,
        digest.CONSOLIDATE_PART_TOKENS // 1000,
        max(cfg.max_parts, 1),
        _nothing_written(target),
        log,
    )


def _written_body(written, text):
    return (
        "Wrote {} lines ({} characters) to {}. The content was generated by the local "
        "model and has not been reviewed. It begins:\n\n{}"
    ).format(written["lines"], written["chars"], written["path"], writer.sample(text))


def qwen_run(command, instruction, cwd=None, timeout_s=None, think=False, output_path=None,
             overwrite=False, cancel=None):
    """Run ``command`` and return the local model's answer to ``instruction`` about its output.

    The cleaned output is saved whole to a log in the store. An empty or small
    output (at most ``QWEN_LOCAL_RAW_MAX`` characters, without ``output_path``)
    comes back as it is. Otherwise the model reads it; with ``output_path``
    its answer goes to that file (checked before the command runs) and only a
    sample comes back. With the model unavailable, the output comes back as
    Bash would return it; material needing more than ``QWEN_LOCAL_MAX_PARTS``
    parts is not read. Every run is recorded in ``runs.jsonl``.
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
    else:
        try:
            answer = digest.consolidate(
                output, instruction, cfg=cfg, think=think, long_output=target is not None,
                cancel=cancel,
            )
        except digest.ModelUnavailable:
            notes.append("local-model-unavailable")
            body = _model_down_body(output, log, target)
        except digest.TooLarge as exc:
            header["source"] = "none"
            notes.append("too-large")
            body = _too_large_body(exc, cfg, log, target)
        except digest.Cancelled:
            header["source"], body = "none", "Cancelled."
            notes.append("cancelled")
        else:
            header["source"], header["parts"] = "local-model", answer["parts"]
            notes.extend(answer["warnings"])
            if target is None:
                body = answer["text"]
            else:
                try:
                    written = writer.write_text(target, answer["text"])
                except OSError as exc:  # keep the answer rather than lose the whole run
                    notes.append("write-failed: {}".format(exc))
                    body = answer["text"]
                else:
                    header["written"] = written["path"]
                    body = _written_body(written, answer["text"])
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
# Generous timeout for a generation request: near the input budget a single
# call can take a few minutes, so the client must not give up early.
CHAT_TIMEOUT = 600  # seconds

# Maximum estimated input tokens accepted by qwen_read_files, leaving the model
# room to reason and reply within its context window.
MAX_INPUT_TOKENS = 110_000


def _chat(messages, cfg, think, max_tokens):
    """Call the model, returning ``{"text", "timings"}`` or ``{"error"}``."""
    try:
        reply = client.chat(
            messages,
            base_url=cfg.base_url,
            model=cfg.model,
            think=think,
            max_tokens=max_tokens,
            timeout=CHAT_TIMEOUT,
        )
    except client.QwenConnectionError:
        return {"error": SERVE_HINT}
    message = reply.get("message") or {}
    return {"text": message.get("content", ""), "timings": reply.get("timings", {})}


QWEN_READ_FILES_SCHEMA = {
    "type": "object",
    "properties": {
        "paths": {
            "type": "array",
            "items": {"type": "string"},
            "description": (
                "Text files to read. A path must not match the sensitive-file "
                "denylist."
            ),
        },
        "instruction": {
            "type": "string",
            "description": "What the local model should do with the file contents.",
        },
        "think": {
            "type": "boolean",
            "description": "Enable the model's extended reasoning mode.",
            "default": False,
        },
        "max_tokens": {
            "type": "integer",
            "description": "Optional cap on the number of tokens the model may generate.",
        },
    },
    "required": ["paths", "instruction"],
    "additionalProperties": False,
}

QWEN_READ_FILES_DESCRIPTION = (
    "Read local text files and delegate an instruction over their contents to "
    "the local model. Paths that match the sensitive-file denylist are refused. "
    "Inputs larger than the context budget are refused before the model is "
    "called. Returns the response text and server timings."
)


def qwen_read_files(paths, instruction, think=False, max_tokens=None):
    """Read permitted files and ask the local model to act on them."""
    cfg = config.load()
    try:
        bundle = files.gather(paths)
    except PermissionError as exc:
        return {"error": str(exc)}
    except OSError as exc:
        return {"error": "could not read files: {}".format(exc)}

    estimated = files.estimate_tokens(bundle)
    if estimated > MAX_INPUT_TOKENS:
        return {
            "error": (
                "input is too large: ~{} estimated tokens exceeds the {}-token "
                "budget by ~{} tokens".format(
                    estimated, MAX_INPUT_TOKENS, estimated - MAX_INPUT_TOKENS
                )
            )
        }

    messages = [{"role": "user", "content": "{}\n\n{}".format(instruction, bundle)}]
    return _chat(messages, cfg, think, max_tokens)


register(
    "qwen_read_files",
    QWEN_READ_FILES_SCHEMA,
    qwen_read_files,
    QWEN_READ_FILES_DESCRIPTION,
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
                response = dispatch(request)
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

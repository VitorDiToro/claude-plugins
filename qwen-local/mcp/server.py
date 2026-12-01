"""qwen-local MCP server: JSON-RPC 2.0 over newline-delimited stdio.

This module provides:

- an extensible tool registry (:data:`TOOLS` plus :func:`register` / :func:`tool`)
  so other modules add tools without touching the dispatch logic;
- :func:`dispatch`, which turns one JSON-RPC request into one response
  (or ``None`` for notifications);
- the tools :func:`qwen_status` and :func:`qwen_read_files`, registered
  through that mechanism; and
- :func:`serve`, the stdio loop, which runs each ``tools/call`` in its own
  thread and honors ``notifications/cancelled``.

Run as a script, it first removes logs older than seven days from the
``.qwen-local/`` store (:meth:`store.Store.prune`), then serves.

Standard library only.
"""

import collections
import json
import sys
import threading

import client
import config
import files
import prereqs
import store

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

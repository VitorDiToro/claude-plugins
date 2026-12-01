"""qwen-local MCP server: JSON-RPC 2.0 over newline-delimited stdio.

This module provides:

- an extensible tool registry (:data:`TOOLS` plus :func:`register` / :func:`tool`)
  so other modules add tools without touching the dispatch logic;
- :func:`dispatch`, which turns one JSON-RPC request into one response
  (or ``None`` for notifications); and
- the first tool, :func:`qwen_status`, registered through that mechanism.

Standard library only.
"""

import json
import shutil
import sys

import client
import config
import files

PROTOCOL_VERSION = "2025-06-18"
SERVER_INFO = {"name": "qwen-local", "version": "1.0.0"}

# JSON-RPC 2.0 error codes.
METHOD_NOT_FOUND = -32601
INVALID_PARAMS = -32602


# --------------------------------------------------------------------------- #
# Tool registry                                                               #
# --------------------------------------------------------------------------- #
class Tool:
    """A callable MCP tool with its advertised schema."""

    __slots__ = ("name", "schema", "fn", "description")

    def __init__(self, name, schema, fn, description=""):
        self.name = name
        self.schema = schema
        self.fn = fn
        self.description = description


# Module-level registry other modules (Tasks 2, 4, ...) extend via register().
TOOLS = {}


def register(name, schema, fn, description=""):
    """Register a tool in :data:`TOOLS`. Returns ``fn`` for decorator use."""
    TOOLS[name] = Tool(name, schema, fn, description)
    return fn


def tool(name, schema, description=""):
    """Decorator form of :func:`register`."""

    def decorator(fn):
        register(name, schema, fn, description)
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


def dispatch(request):
    """Handle one JSON-RPC 2.0 request; return the response or ``None``.

    ``None`` is returned for notifications (requests without an ``id``) and for
    the ``notifications/initialized`` lifecycle message.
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
# Command-line tools this plugin may invoke for network and service inspection.
NET_BINARIES = (
    "nmap",
    "dig",
    "host",
    "nc",
    "ncat",
    "nikto",
    "sqlmap",
    "gobuster",
    "ffuf",
    "openssl",
    "ping",
    "traceroute",
    "curl",
    "whatweb",
    "wfuzz",
)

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
    "Report the status of the local model server: whether its OpenAI-compatible "
    "endpoint is reachable, the configured model name, and which network and "
    "service-inspection command-line tools are available on PATH. Use this before "
    "delegating work to confirm the server is running."
)


def qwen_status():
    """Return a status snapshot of the local model server and available tools."""
    cfg = config.load()
    tools_available = {name: bool(shutil.which(name)) for name in NET_BINARIES}

    result = {
        "up": False,
        "base_url": cfg.base_url,
        "model": cfg.model,
        "tools_available": tools_available,
    }

    try:
        models = client.list_models(cfg.base_url)
        result["up"] = True
        result["models_served"] = models
    except ConnectionError:
        result["up"] = False
        result["hint"] = SERVE_HINT

    return result


register("qwen_status", QWEN_STATUS_SCHEMA, qwen_status, QWEN_STATUS_DESCRIPTION)


# --------------------------------------------------------------------------- #
# Tools: qwen_ask / qwen_read_files                                           #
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


QWEN_ASK_SCHEMA = {
    "type": "object",
    "properties": {
        "prompt": {
            "type": "string",
            "description": "The question or instruction to send to the local model.",
        },
        "system": {
            "type": "string",
            "description": "Optional system message that sets the model's role or constraints.",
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
    "required": ["prompt"],
    "additionalProperties": False,
}

QWEN_ASK_DESCRIPTION = (
    "Delegate a text question to the local model and return its answer. Sends a "
    "single user message (with an optional system message) and reports the "
    "response text and server timings. Use this to offload a self-contained "
    "prompt without consuming the orchestrator's context."
)


def qwen_ask(prompt, system=None, think=False, max_tokens=None):
    """Send a single prompt (plus optional system message) to the local model."""
    cfg = config.load()
    messages = []
    if system:
        messages.append({"role": "system", "content": system})
    messages.append({"role": "user", "content": prompt})
    return _chat(messages, cfg, think, max_tokens)


QWEN_READ_FILES_SCHEMA = {
    "type": "object",
    "properties": {
        "paths": {
            "type": "array",
            "items": {"type": "string"},
            "description": (
                "Text files to read. Each path must resolve inside a configured "
                "root and must not match the sensitive-file denylist."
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
    "the local model. Paths are restricted to the configured roots and refused "
    "if they match the sensitive-file denylist. Inputs larger than the context "
    "budget are refused before the model is called. Returns the response text "
    "and server timings."
)


def qwen_read_files(paths, instruction, think=False, max_tokens=None):
    """Read permitted files and ask the local model to act on them."""
    cfg = config.load()
    try:
        bundle = files.gather(paths, cfg.roots)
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


register("qwen_ask", QWEN_ASK_SCHEMA, qwen_ask, QWEN_ASK_DESCRIPTION)
register(
    "qwen_read_files",
    QWEN_READ_FILES_SCHEMA,
    qwen_read_files,
    QWEN_READ_FILES_DESCRIPTION,
)


# --------------------------------------------------------------------------- #
# stdio transport                                                            #
# --------------------------------------------------------------------------- #
def serve(stdin=None, stdout=None):
    """Run the newline-delimited JSON-RPC loop over stdio until EOF."""
    stdin = sys.stdin if stdin is None else stdin
    stdout = sys.stdout if stdout is None else stdout
    for line in stdin:
        line = line.strip()
        if not line:
            continue
        try:
            request = json.loads(line)
        except json.JSONDecodeError:
            continue
        response = dispatch(request)
        if response is not None:
            stdout.write(json.dumps(response) + "\n")
            stdout.flush()


if __name__ == "__main__":
    serve()

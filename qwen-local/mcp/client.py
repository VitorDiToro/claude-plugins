"""Minimal HTTP client for an OpenAI-compatible server (llama-server).

Standard library only (``urllib`` and ``http.client``). Three calls are exposed:

- :func:`context_size` -- ``GET  {base_url}/v1/models``
- :func:`tokenize`     -- ``POST {base_url}/tokenize`` (llama-server)
- :func:`chat`         -- ``POST {base_url}/v1/chat/completions``

Network failures surface as :class:`QwenConnectionError`, a ``ConnectionError``
subclass, so callers can catch the standard base type. A chat request aborted
through its ``cancel`` event raises :class:`QwenCancelled` instead, and one the
server refuses because the prompt does not fit its context raises
:class:`QwenContextExceeded`.
"""

import http.client
import json
import socket
import threading
import urllib.error
import urllib.parse
import urllib.request

# Seconds between checks of the cancel event while a chat request is in flight.
CANCEL_POLL = 0.05


class QwenConnectionError(ConnectionError):
    """Raised when the local model server cannot be reached or errors out."""


class QwenCancelled(Exception):
    """Raised when a chat request is aborted because its cancel event was set."""


class QwenContextExceeded(Exception):
    """Raised when the server refuses a chat request whose prompt does not fit its context.

    The server is up: the request was too long. Not a :class:`QwenConnectionError`.
    """


def _shutdown_on_cancel(sock, cancel, finished):
    """Shut ``sock`` down once ``cancel`` is set, unless ``finished`` is set first.

    Shutting the socket down makes the request's blocked read return at once.
    """
    while not finished.is_set():
        if cancel.wait(CANCEL_POLL):
            try:
                sock.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
            return


def _connection(url, timeout):
    """Return ``(connection, path)`` for an ``http(s)://`` URL (not yet connected).

    Raises :class:`QwenConnectionError` for a malformed URL.
    """
    try:
        parts = urllib.parse.urlsplit(url)
        port = parts.port
    except ValueError as exc:
        raise QwenConnectionError(f"bad URL {url}: {exc}") from exc
    if parts.scheme not in ("http", "https") or not parts.hostname:
        raise QwenConnectionError(f"bad URL {url}: expected http://host[:port]")
    if parts.scheme == "https":
        conn = http.client.HTTPSConnection(parts.hostname, port, timeout=timeout)
    else:
        conn = http.client.HTTPConnection(parts.hostname, port, timeout=timeout)
    return conn, parts.path or "/"


def _post(url, payload, timeout, cancel=None):
    """POST ``payload`` as JSON to ``url``; return ``(status, raw body)``.

    The request runs in the calling thread. When ``cancel`` (a
    ``threading.Event``) is set while it is in flight, a watcher thread shuts
    the socket down and :class:`QwenCancelled` is raised. A transport failure
    raises :class:`QwenConnectionError`.
    """
    if cancel is not None and cancel.is_set():
        raise QwenCancelled(f"request to {url} cancelled")

    conn, path = _connection(url, timeout)
    body = json.dumps(payload).encode("utf-8")
    headers = {"Content-Type": "application/json", "Accept": "application/json"}
    finished = threading.Event()
    watcher = None
    try:
        conn.connect()
        if cancel is not None:
            watcher = threading.Thread(
                target=_shutdown_on_cancel, args=(conn.sock, cancel, finished), daemon=True
            )
            watcher.start()
        conn.request("POST", path, body=body, headers=headers)
        resp = conn.getresponse()
        status, raw = resp.status, resp.read()
    except (OSError, http.client.HTTPException) as exc:
        if cancel is not None and cancel.is_set():
            raise QwenCancelled(f"request to {url} cancelled") from exc
        raise QwenConnectionError(f"cannot reach {url}: {exc}") from exc
    finally:
        finished.set()
        if watcher is not None:
            watcher.join()
        conn.close()

    if cancel is not None and cancel.is_set():
        raise QwenCancelled(f"request to {url} cancelled")
    return status, raw


def _json_reply(url, status, raw):
    """The decoded JSON of a 2xx reply; :class:`QwenConnectionError` otherwise."""
    if not 200 <= status < 300:
        raise QwenConnectionError(f"cannot reach {url}: HTTP {status}")
    try:
        return json.loads(raw.decode("utf-8"))
    except ValueError as exc:
        raise QwenConnectionError(f"bad response from {url}: {exc}") from exc


def _context_exceeded(raw):
    """Whether an HTTP 400 body says the prompt does not fit the server's context.

    llama-server answers ``{"error": {"type": "exceed_context_size_error", ...}}``;
    other servers (and older llama-server builds) say so in the message.
    """
    try:
        data = json.loads(raw.decode("utf-8"))
    except ValueError:
        return False
    error = data.get("error") if isinstance(data, dict) else None
    if not isinstance(error, dict):
        return False
    if error.get("type") == "exceed_context_size_error":
        return True
    message = error.get("message")
    message = message.lower() if isinstance(message, str) else ""
    return "exceed" in message and "context" in message


def context_size(base_url, timeout=3.0):
    """Return the context window (``meta.n_ctx``) of the first served model.

    llama-server reports the context it was started with under ``meta.n_ctx``
    of each ``GET {base_url}/v1/models`` entry. Returns ``None`` if the field
    is absent.

    Raises :class:`QwenConnectionError` if the server is unreachable, times out,
    returns a non-2xx status, or sends a body that is not valid JSON.
    """
    url = f"{base_url}/v1/models"
    request = urllib.request.Request(
        url, method="GET", headers={"Accept": "application/json"}
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout) as resp:
            data = json.loads(resp.read().decode("utf-8"))
    except urllib.error.URLError as exc:  # includes HTTPError and socket timeouts
        raise QwenConnectionError(f"cannot reach {url}: {exc}") from exc
    except (OSError, ValueError) as exc:
        raise QwenConnectionError(f"bad response from {url}: {exc}") from exc

    entries = data.get("data") if isinstance(data, dict) else None
    first = entries[0] if isinstance(entries, list) and entries else None
    meta = first.get("meta") if isinstance(first, dict) else None
    n_ctx = meta.get("n_ctx") if isinstance(meta, dict) else None
    return n_ctx if isinstance(n_ctx, int) else None


def tokenize(text, *, base_url, timeout=60.0):
    """Return how many tokens the server's model makes of ``text``.

    Uses llama-server's ``POST {base_url}/tokenize`` (``{"content": text}``,
    answered with ``{"tokens": [ids...]}``). Returns ``None`` when the server
    does not offer it: HTTP 404 or 405, or a reply without a ``tokens`` list.

    Raises :class:`QwenConnectionError` when the server cannot be reached,
    times out, or answers with another error status.
    """
    url = f"{base_url}/tokenize"
    status, raw = _post(url, {"content": text}, timeout)
    if status in (404, 405):
        return None
    if not 200 <= status < 300:
        raise QwenConnectionError(f"cannot reach {url}: HTTP {status}")
    try:
        data = json.loads(raw.decode("utf-8"))
    except ValueError:
        return None
    tokens = data.get("tokens") if isinstance(data, dict) else None
    return len(tokens) if isinstance(tokens, list) else None


def chat(messages, *, base_url, model, tools=None, think=False, max_tokens=None, timeout,
         cancel=None):
    """Send a chat completion; return ``{"message", "timings", "finish_reason"}``.

    ``chat_template_kwargs={"enable_thinking": think}`` is always passed so the
    local model's thinking mode is controlled explicitly. ``tools`` and
    ``max_tokens`` are included only when provided. ``finish_reason`` is the
    first choice's (e.g. ``"stop"`` or ``"length"``), or ``None`` if absent.

    Raises :class:`QwenCancelled` when ``cancel`` (a ``threading.Event``) is set
    while the request is in flight, :class:`QwenContextExceeded` when the
    server refuses the request (HTTP 400) because it does not fit its context,
    and :class:`QwenConnectionError` on transport failure or a bad response.
    """
    payload = {
        "model": model,
        "messages": messages,
        "chat_template_kwargs": {"enable_thinking": think},
    }
    if tools is not None:
        payload["tools"] = tools
    if max_tokens is not None:
        payload["max_tokens"] = max_tokens

    url = f"{base_url}/v1/chat/completions"
    status, raw = _post(url, payload, timeout, cancel)
    if status == 400 and _context_exceeded(raw):
        raise QwenContextExceeded(f"the request to {url} does not fit the server's context")
    data = _json_reply(url, status, raw)

    choices = data.get("choices") or []
    choice = choices[0] if choices else {}
    return {
        "message": choice.get("message", {}),
        "timings": data.get("timings", {}),
        "finish_reason": choice.get("finish_reason"),
    }

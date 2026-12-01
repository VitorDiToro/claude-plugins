"""Minimal HTTP client for an OpenAI-compatible server (llama-server).

Standard library only (``urllib`` and ``http.client``). Two calls are exposed:

- :func:`context_size` -- ``GET  {base_url}/v1/models``
- :func:`chat`         -- ``POST {base_url}/v1/chat/completions``

Network failures surface as :class:`QwenConnectionError`, a ``ConnectionError``
subclass, so callers can catch the standard base type. A chat request aborted
through its ``cancel`` event raises :class:`QwenCancelled` instead.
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
    parts = urllib.parse.urlsplit(url)
    try:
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


def _post_json(url, payload, timeout, cancel=None):
    """POST ``payload`` as JSON to ``url`` and return the decoded JSON reply.

    The request runs in the calling thread. When ``cancel`` (a
    ``threading.Event``) is set while it is in flight, a watcher thread shuts
    the socket down and :class:`QwenCancelled` is raised. Any other failure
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
    if not 200 <= status < 300:
        raise QwenConnectionError(f"cannot reach {url}: HTTP {status}")
    try:
        return json.loads(raw.decode("utf-8"))
    except ValueError as exc:
        raise QwenConnectionError(f"bad response from {url}: {exc}") from exc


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


def chat(messages, *, base_url, model, tools=None, think=False, max_tokens=None, timeout,
         cancel=None):
    """Send a chat completion; return ``{"message", "timings", "finish_reason"}``.

    ``chat_template_kwargs={"enable_thinking": think}`` is always passed so the
    local model's thinking mode is controlled explicitly. ``tools`` and
    ``max_tokens`` are included only when provided. ``finish_reason`` is the
    first choice's (e.g. ``"stop"`` or ``"length"``), or ``None`` if absent.

    Raises :class:`QwenCancelled` when ``cancel`` (a ``threading.Event``) is set
    while the request is in flight, and :class:`QwenConnectionError` on
    transport failure or a bad response.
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
    data = _post_json(url, payload, timeout, cancel)

    choices = data.get("choices") or []
    choice = choices[0] if choices else {}
    return {
        "message": choice.get("message", {}),
        "timings": data.get("timings", {}),
        "finish_reason": choice.get("finish_reason"),
    }

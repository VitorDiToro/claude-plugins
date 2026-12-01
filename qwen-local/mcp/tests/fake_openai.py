"""Reusable in-process fake of an OpenAI-compatible server (e.g. llama-server).

Test helper -- not a test module. It starts an ``http.server.ThreadingHTTPServer``
bound to ``127.0.0.1:0`` and answers the endpoints this plugin talks to:

- ``GET  /v1/models``            -- the model list read by ``client.context_size``.
- ``POST /v1/chat/completions``  -- the chat endpoint used by ``client.chat``.
- ``POST /tokenize``             -- llama-server's token count, used by
  ``client.tokenize`` (answered only when ``tokens_per_char`` is set).

All are scriptable, so tests can drive the tools with canned responses. Use it
as a context manager::

    with FakeOpenAI(models=["qwen3.6"]) as fake:
        base_url = fake.base_url
        ...

or drive it by hand with ``start()`` / ``stop()``.
"""

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

# llama-server's reply to a request whose prompt does not fit its context.
CONTEXT_EXCEEDED = {
    "error": {
        "code": 400,
        "type": "exceed_context_size_error",
        "message": "the request exceeds the available context size",
    }
}


class _Handler(BaseHTTPRequestHandler):
    # Silence the default stderr request logging so test output stays pristine.
    def log_message(self, *args):
        return

    def _send_json(self, code, payload):
        body = json.dumps(payload).encode("utf-8")
        try:
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
        except ConnectionError:
            # The client hung up first (a cancelled request): nothing to answer.
            return

    def do_GET(self):
        ctrl = self.server.controller
        if self.path.rstrip("/") == "/v1/models":
            if ctrl.models_status != 200:
                self._send_json(ctrl.models_status, {"error": {"message": "unavailable"}})
                return
            entries = [{"id": m, "object": "model"} for m in ctrl.models]
            if ctrl.n_ctx is not None:
                for entry in entries:
                    entry["meta"] = {"n_ctx": ctrl.n_ctx}
            data = {"object": "list", "data": entries}
            self._send_json(200, data)
        else:
            self._send_json(404, {"error": {"message": "not found"}})

    def do_POST(self):
        ctrl = self.server.controller
        length = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(length) if length else b""
        try:
            request = json.loads(raw.decode("utf-8")) if raw else {}
        except json.JSONDecodeError:
            request = {}
        if self.path.rstrip("/") == "/tokenize":
            ctrl.tokenize_requests.append(request)
            if ctrl.tokens_per_char is None:
                self._send_json(404, {"error": {"message": "not found"}})
                return
            count = round(len(request.get("content", "")) * ctrl.tokens_per_char)
            self._send_json(200, {"tokens": [1] * count})
            return
        ctrl.requests.append((self.path, request))
        if self.path.rstrip("/") == "/v1/chat/completions":
            if ctrl.chat_status != 200:
                self._send_json(ctrl.chat_status, {"error": {"message": "unavailable"}})
                return
            if ctrl.context_limit is not None and ctrl.tokens(request) > ctrl.context_limit:
                self._send_json(400, CONTEXT_EXCEEDED)
                return
            self._send_json(200, ctrl.next_chat_response(request))
        else:
            self._send_json(404, {"error": {"message": "not found"}})


class _Server(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True


class FakeOpenAI:
    """Scriptable OpenAI-compatible server for tests.

    Parameters
    ----------
    models:
        model ids returned by ``GET /v1/models``.
    chat_response:
        the ``POST /v1/chat/completions`` reply. Either a dict (returned as-is)
        or a callable ``request_dict -> dict``. Defaults to a minimal, valid
        chat-completion payload.
    models_status:
        HTTP status for ``/v1/models`` (set to e.g. 503 to simulate a server
        that is reachable but not ready).
    n_ctx:
        context window reported as ``meta.n_ctx`` of each ``/v1/models`` entry,
        as llama-server does; omitted when ``None``.
    chat_status:
        HTTP status for ``/v1/chat/completions`` (set to e.g. 500 to simulate a
        model error). The request is still recorded. It is read per request, so
        a test may change ``chat_status`` between requests.
    tokens_per_char:
        how many tokens a character counts for. When set, ``POST /tokenize``
        answers ``{"tokens": [...]}`` with ``round(len(content) * tokens_per_char)``
        ids, as llama-server does; when ``None`` (the default) it answers 404,
        like a server without that endpoint.
    context_limit:
        the server's context, in tokens. A chat request whose messages come to
        more (their characters times ``tokens_per_char``, or divided by 3.5 when
        that is unset) is answered with HTTP 400 ``exceed_context_size_error``,
        as llama-server does. The rejected request is still recorded.
    """

    def __init__(self, models=("qwen3.6",), chat_response=None, models_status=200, n_ctx=None,
                 chat_status=200, tokens_per_char=None, context_limit=None):
        self.models = list(models)
        self.models_status = models_status
        self.chat_status = chat_status
        self.n_ctx = n_ctx
        self.tokens_per_char = tokens_per_char
        self.context_limit = context_limit
        self._chat_response = chat_response
        self.requests = []  # recorded [(path, parsed_body), ...], except /tokenize
        self.tokenize_requests = []  # recorded /tokenize bodies
        self._server = None
        self._thread = None

    # -- scripting -------------------------------------------------------
    def tokens(self, request):
        """Tokens the messages of a chat ``request`` come to, by this fake's count."""
        chars = sum(len(m.get("content") or "") for m in request.get("messages", []))
        if self.tokens_per_char is None:
            return chars / 3.5
        return chars * self.tokens_per_char

    def set_chat_response(self, response):
        self._chat_response = response

    def next_chat_response(self, request):
        cr = self._chat_response
        if callable(cr):
            return cr(request)
        if cr is not None:
            return cr
        return {
            "id": "chatcmpl-fake",
            "object": "chat.completion",
            "model": request.get("model", "qwen3.6"),
            "choices": [
                {
                    "index": 0,
                    "message": {"role": "assistant", "content": ""},
                    "finish_reason": "stop",
                }
            ],
            "timings": {},
        }

    # -- lifecycle -------------------------------------------------------
    @property
    def base_url(self):
        host, port = self._server.server_address
        return f"http://127.0.0.1:{port}"

    def start(self):
        self._server = _Server(("127.0.0.1", 0), _Handler)
        self._server.controller = self
        # A short poll interval keeps stop() (shutdown waits for one poll) fast.
        self._thread = threading.Thread(
            target=self._server.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True
        )
        self._thread.start()
        return self

    def stop(self):
        if self._server is not None:
            self._server.shutdown()
            self._server.server_close()
        if self._thread is not None:
            self._thread.join(timeout=2)
        self._server = None
        self._thread = None

    def __enter__(self):
        return self.start()

    def __exit__(self, *exc):
        self.stop()
        return False

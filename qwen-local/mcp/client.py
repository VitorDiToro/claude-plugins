"""Minimal HTTP client for an OpenAI-compatible server (llama-server).

Standard library only (``urllib``). Two calls are exposed:

- :func:`list_models` -- ``GET  {base_url}/v1/models``
- :func:`chat`        -- ``POST {base_url}/v1/chat/completions``

Network failures surface as :class:`QwenConnectionError`, a ``ConnectionError``
subclass, so callers can catch the standard base type.
"""

import json
import urllib.error
import urllib.request


class QwenConnectionError(ConnectionError):
    """Raised when the local model server cannot be reached or errors out."""


def _post_json(url, payload, timeout):
    body = json.dumps(payload).encode("utf-8")
    request = urllib.request.Request(
        url,
        data=body,
        method="POST",
        headers={"Content-Type": "application/json", "Accept": "application/json"},
    )
    with urllib.request.urlopen(request, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))


def list_models(base_url, timeout=3.0):
    """Return the list of model ids served at ``{base_url}/v1/models``.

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

    entries = data.get("data", []) if isinstance(data, dict) else []
    models = []
    for entry in entries:
        if isinstance(entry, dict) and entry.get("id"):
            models.append(entry["id"])
        elif isinstance(entry, str) and entry:
            models.append(entry)
    return models


def chat(messages, *, base_url, model, tools=None, think=False, max_tokens=None, timeout):
    """Send a chat completion and return ``{"message": ..., "timings": ...}``.

    ``chat_template_kwargs={"enable_thinking": think}`` is always passed so the
    local model's thinking mode is controlled explicitly. ``tools`` and
    ``max_tokens`` are included only when provided.

    Raises :class:`QwenConnectionError` on transport failure or a bad response.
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
    try:
        data = _post_json(url, payload, timeout)
    except urllib.error.URLError as exc:
        raise QwenConnectionError(f"cannot reach {url}: {exc}") from exc
    except (OSError, ValueError) as exc:
        raise QwenConnectionError(f"bad response from {url}: {exc}") from exc

    choices = data.get("choices") or []
    message = choices[0].get("message", {}) if choices else {}
    return {"message": message, "timings": data.get("timings", {})}

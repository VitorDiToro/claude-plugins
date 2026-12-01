"""Configuration for the qwen-local MCP server.

All settings come from ``QWEN_LOCAL_*`` environment variables with sensible
defaults, so the server runs with zero configuration against a local
llama-server listening on ``127.0.0.1:8080``.
"""

import os


class Config:
    """Resolved runtime configuration.

    Attributes
    ----------
    base_url:
        Base URL of the OpenAI-compatible server, without a trailing ``/v1``
        (the client appends ``/v1/...`` itself).
    model:
        Model id to request from the server.
    runs_dir:
        Directory holding the saved full outputs and the run log.
    raw_max:
        Outputs of at most this many characters are returned as they are,
        without going through the model.
    cmd_timeout:
        Default time limit for a command, in seconds.
    max_parts:
        Maximum number of parts the material of one call may be split into.
    """

    __slots__ = ("base_url", "model", "runs_dir", "raw_max", "cmd_timeout", "max_parts")

    def __init__(self, base_url, model, runs_dir, raw_max, cmd_timeout, max_parts):
        self.base_url = base_url
        self.model = model
        self.runs_dir = runs_dir
        self.raw_max = raw_max
        self.cmd_timeout = cmd_timeout
        self.max_parts = max_parts

    def __repr__(self):
        return (
            "Config(base_url={!r}, model={!r}, runs_dir={!r}, raw_max={!r}, "
            "cmd_timeout={!r}, max_parts={!r})".format(
                self.base_url,
                self.model,
                self.runs_dir,
                self.raw_max,
                self.cmd_timeout,
                self.max_parts,
            )
        )


DEFAULT_URL = "http://127.0.0.1:8080"
DEFAULT_MODEL = "qwen3.6"
DEFAULT_RUNS = "./.qwen-local"
DEFAULT_RAW_MAX = 7000  # characters (~2K tokens)
DEFAULT_CMD_TIMEOUT = 600  # seconds
DEFAULT_MAX_PARTS = 8


def _base_url(raw):
    """Normalize a configured URL into a base URL without a trailing ``/v1``."""
    url = raw.strip().rstrip("/")
    if url.endswith("/v1"):
        url = url[: -len("/v1")]
    return url


def _int(env, name, default):
    """Read integer setting ``name``; a missing or non-integer value gives ``default``."""
    try:
        return int(env[name])
    except (KeyError, ValueError):
        return default


def load(environ=None):
    """Build a :class:`Config` from the environment (``os.environ`` by default)."""
    env = os.environ if environ is None else environ

    return Config(
        base_url=_base_url(env.get("QWEN_LOCAL_URL", DEFAULT_URL)),
        model=env.get("QWEN_LOCAL_MODEL", DEFAULT_MODEL),
        runs_dir=env.get("QWEN_LOCAL_RUNS", DEFAULT_RUNS),
        raw_max=_int(env, "QWEN_LOCAL_RAW_MAX", DEFAULT_RAW_MAX),
        cmd_timeout=_int(env, "QWEN_LOCAL_CMD_TIMEOUT", DEFAULT_CMD_TIMEOUT),
        max_parts=_int(env, "QWEN_LOCAL_MAX_PARTS", DEFAULT_MAX_PARTS),
    )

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
    scope_path:
        Path to the single, user-owned scope file that bounds autonomous
        network actions (used by later tasks).
    runs_dir:
        Directory where autonomous runs are logged (used by later tasks).
    roots:
        Filesystem roots the server is allowed to read from.
    agent_sudo:
        Whether the autonomous loop may propose privileged commands.
    """

    __slots__ = ("base_url", "model", "scope_path", "runs_dir", "roots", "agent_sudo")

    def __init__(self, base_url, model, scope_path, runs_dir, roots, agent_sudo):
        self.base_url = base_url
        self.model = model
        self.scope_path = scope_path
        self.runs_dir = runs_dir
        self.roots = roots
        self.agent_sudo = agent_sudo

    def __repr__(self):
        return (
            "Config(base_url={!r}, model={!r}, scope_path={!r}, runs_dir={!r}, "
            "roots={!r}, agent_sudo={!r})".format(
                self.base_url,
                self.model,
                self.scope_path,
                self.runs_dir,
                self.roots,
                self.agent_sudo,
            )
        )


DEFAULT_URL = "http://127.0.0.1:8080"
DEFAULT_MODEL = "qwen3.6"
DEFAULT_SCOPE = "~/.config/qwen-local/scope.txt"
DEFAULT_RUNS = "./.qwen-local/runs/"


def _base_url(raw):
    """Normalize a configured URL into a base URL without a trailing ``/v1``."""
    url = raw.strip().rstrip("/")
    if url.endswith("/v1"):
        url = url[: -len("/v1")]
    return url


def load(environ=None):
    """Build a :class:`Config` from the environment (``os.environ`` by default)."""
    env = os.environ if environ is None else environ

    base_url = _base_url(env.get("QWEN_LOCAL_URL", DEFAULT_URL))
    model = env.get("QWEN_LOCAL_MODEL", DEFAULT_MODEL)
    scope_path = os.path.expanduser(env.get("QWEN_LOCAL_SCOPE", DEFAULT_SCOPE))
    runs_dir = env.get("QWEN_LOCAL_RUNS", DEFAULT_RUNS)

    roots_raw = env.get("QWEN_LOCAL_ROOTS")
    if roots_raw:
        roots = [p for p in roots_raw.split(":") if p]
    else:
        roots = [os.getcwd()]

    agent_sudo = env.get("QWEN_LOCAL_AGENT_SUDO", "0") == "1"

    return Config(
        base_url=base_url,
        model=model,
        scope_path=scope_path,
        runs_dir=runs_dir,
        roots=roots,
        agent_sudo=agent_sudo,
    )

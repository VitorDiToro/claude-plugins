"""The command validator — the security-sensitive core of qwen-local.

Every command the local model proposes is checked here before it may run. The
design is deliberately *best-effort* on the scope side (the user has accepted
the residual risk that a local command could still reach the network), and
*conservative on refusal*: when a known network tool is present but its target
cannot be parsed with confidence, the command is refused rather than passed
through.

Public surface (consumed by the autonomous loop in a later task):

- :func:`load_scope` → :class:`Scope` (``.entries``, ``.sha256``, ``.is_empty``).
- :func:`host_in_scope` — IP/CIDR and name/subdomain matching; empty scope is
  always out of scope.
- :func:`resolve` — ``socket.getaddrinfo`` A/AAAA lookup (tests monkeypatch it).
- :func:`extract_targets` — ``[]`` for a local command, a list of hosts/IPs for
  a known network tool, or ``None`` when a known tool's target will not parse.
- :func:`check_command` → a ``Decision`` dict. Order: host-protection first,
  then :func:`extract_targets`, then (for a network tool) resolve + scope-check.

Standard library only.
"""

import hashlib
import ipaddress
import os
import re
import socket


# ==========================================================================
# Scope
# ==========================================================================
class Scope:
    """A parsed scope file.

    Attributes
    ----------
    entries:
        The non-blank, non-comment lines, in file order.
    sha256:
        Hex digest of the raw file bytes (``sha256`` of empty bytes if the file
        was missing or unreadable), so a run can record exactly what bounded it.
    is_empty:
        ``True`` when there are no usable entries (including a missing file). An
        empty scope authorizes nothing.
    """

    __slots__ = ("entries", "sha256", "is_empty")

    def __init__(self, entries, sha256, is_empty):
        self.entries = entries
        self.sha256 = sha256
        self.is_empty = is_empty

    def __repr__(self):
        return "Scope(entries={!r}, sha256={!r}, is_empty={!r})".format(
            self.entries, self.sha256, self.is_empty
        )


def load_scope(scope_path):
    """Load the scope file at ``scope_path`` into a :class:`Scope`.

    Blank lines and ``#`` comments are ignored. A missing or unreadable file is
    treated as an empty scope (``is_empty=True``), never as an error, so a
    missing scope fails safe (it authorizes nothing).
    """
    try:
        with open(scope_path, "rb") as handle:
            raw = handle.read()
    except OSError:
        return Scope(entries=[], sha256=hashlib.sha256(b"").hexdigest(), is_empty=True)

    sha256 = hashlib.sha256(raw).hexdigest()
    entries = []
    for line in raw.decode("utf-8", errors="replace").splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        entries.append(stripped)
    return Scope(entries=entries, sha256=sha256, is_empty=not entries)


# ==========================================================================
# Scope matching
# ==========================================================================
def _as_network(text):
    """Return ``text`` as an ``ip_network`` (host-bits allowed), else ``None``."""
    try:
        return ipaddress.ip_network(text, strict=False)
    except ValueError:
        return None


def host_in_scope(host_or_ip, scope):
    """Return ``True`` if ``host_or_ip`` is authorized by ``scope``.

    - An empty scope authorizes nothing and always returns ``False``.
    - An IP (or CIDR) target matches when it is contained in (a subnet of) any
      IP/CIDR entry of the same address family.
    - A name matches when it equals a plain entry exactly, or is that entry or a
      subdomain of a ``.``-prefixed entry (``a.lab.test`` matches ``.lab.test``).

    Matching is case-insensitive for names. Name entries never match IPs and IP
    entries never match names, so a names-only scope cannot authorize an IP.
    """
    if scope.is_empty:
        return False

    target_net = _as_network(host_or_ip)
    if target_net is not None:
        # An IP or CIDR target: require containment in a same-family IP entry.
        for entry in scope.entries:
            entry_net = _as_network(entry)
            if entry_net is None or entry_net.version != target_net.version:
                continue
            if target_net.subnet_of(entry_net):
                return True
        return False

    # A name target: compare against name entries only.
    name = host_or_ip.lower().rstrip(".")
    for entry in scope.entries:
        if _as_network(entry) is not None:
            continue  # IP/CIDR entry cannot authorize a name
        ent = entry.lower().rstrip(".")
        if ent.startswith("."):
            apex = ent[1:]
            if name == apex or name.endswith(ent):
                return True
        elif name == ent:
            return True
    return False


# ==========================================================================
# DNS resolution (monkeypatched in tests)
# ==========================================================================
def resolve(host):
    """Resolve ``host`` to its A/AAAA addresses; ``[]`` on any failure.

    Returning ``[]`` rather than raising lets :func:`check_command` treat an
    unresolvable name as "cannot verify" and refuse it.
    """
    try:
        infos = socket.getaddrinfo(host, None, proto=socket.IPPROTO_TCP)
    except (socket.gaierror, OSError, UnicodeError):
        return []
    ips = []
    for info in infos:
        ip = info[4][0]
        if ip not in ips:
            ips.append(ip)
    return ips


# ==========================================================================
# Target extraction
# ==========================================================================
# A valid DNS-ish hostname (labels of alnum/underscore/hyphen, 1-253 chars).
_HOSTNAME_RE = re.compile(
    r"^(?=.{1,253}\.?$)"
    r"[A-Za-z0-9_](?:[A-Za-z0-9_-]{0,62}[A-Za-z0-9_])?"
    r"(?:\.[A-Za-z0-9_](?:[A-Za-z0-9_-]{0,62}[A-Za-z0-9_])?)*\.?$"
)


def _looks_like_target(token):
    """True if ``token`` is a plausible host target (IP, CIDR, or hostname)."""
    if not token:
        return False
    if _as_network(token) is not None:
        return True
    core = token.rstrip(".")
    # Reject all-numeric tokens (ports, counts) that are not valid IPs.
    if core.replace(".", "").isdigit():
        return False
    return bool(_HOSTNAME_RE.match(token))


def _host_from_url(token):
    """Extract the host from a URL or ``host[:port][/path]`` token, else ``None``."""
    if not token:
        return None
    s = token.strip()
    if "://" in s:
        s = s.split("://", 1)[1]
    for sep in ("/", "?", "#"):
        s = s.split(sep, 1)[0]
    if not s:
        return None
    if "@" in s:  # strip user[:pass]@
        s = s.rsplit("@", 1)[1]
    if s.startswith("["):  # [IPv6]:port
        end = s.find("]")
        if end == -1:
            return None
        return s[1:end] or None
    if ":" in s:  # host:port (only a numeric suffix is a port)
        head, _, tail = s.rpartition(":")
        if tail.isdigit() and head:
            s = head
    return s or None


def _split_hostport(token):
    """Return the host part of a ``host:port`` / ``[ipv6]:port`` token."""
    return _host_from_url(token)


def _positionals(args, value_flags):
    """Return the positional tokens in ``args``, skipping flags and their values.

    A token starting with ``-`` is a flag; if it is in ``value_flags`` (and has
    no inline ``=value``) it also consumes the following token. ``--`` ends
    option parsing. This is intentionally simple: an unknown value-taking flag
    may leak its value as a positional, which the per-tool callers defend
    against by validating candidates with :func:`_looks_like_target`.
    """
    pos = []
    i = 0
    n = len(args)
    while i < n:
        a = args[i]
        if a == "--":
            pos.extend(args[i + 1 :])
            break
        if a.startswith("-") and a != "-":
            if "=" in a:
                i += 1
                continue
            if a in value_flags:
                i += 2
                continue
            i += 1
            continue
        pos.append(a)
        i += 1
    return pos


# --- per-tool value-flag tables (flags whose following token is NOT a target) --
_NMAP_VALUE_FLAGS = frozenset(
    {
        "-p", "--top-ports", "-oN", "-oX", "-oG", "-oA", "-oS", "-iL", "-iR",
        "-e", "-g", "--source-port", "-S", "--data", "--data-string",
        "--data-length", "--ip-options", "--ttl", "--spoof-mac", "--script",
        "--script-args", "--script-args-file", "--max-retries", "--host-timeout",
        "--scan-delay", "--max-scan-delay", "--min-rate", "--max-rate",
        "--min-hostgroup", "--max-hostgroup", "--min-parallelism",
        "--max-parallelism", "--min-rtt-timeout", "--max-rtt-timeout",
        "--initial-rtt-timeout", "--excludefile", "--exclude", "--mtu",
        "--proxies", "--dns-servers", "--datadir", "--stats-every", "--resume",
        "-b", "--version-intensity", "-D",
    }
)
_PING_VALUE_FLAGS = frozenset(
    {"-c", "-i", "-s", "-W", "-t", "-I", "-w", "-M", "-S", "-l", "-p", "-Q", "-T"}
)
_TRACEROUTE_VALUE_FLAGS = frozenset(
    {"-f", "-g", "-i", "-m", "-N", "-p", "-q", "-s", "-t", "-w", "-z", "--sport"}
)
_NC_VALUE_FLAGS = frozenset(
    {"-p", "-s", "-w", "-X", "-x", "-e", "-c", "-b", "-g", "-G", "-i", "-m",
     "-O", "-P", "-q", "-T", "-I", "-o"}
)
_HOST_VALUE_FLAGS = frozenset({"-c", "-N", "-R", "-W", "-m", "-p", "-t"})


def _extract_nmap(argv):
    pos = _positionals(argv[1:], _NMAP_VALUE_FLAGS)
    if not pos:
        return None
    # Every positional must look like a target; anything else (a range, a
    # stray filename) means we are not confident, so refuse by returning None.
    if any(not _looks_like_target(p) for p in pos):
        return None
    return list(pos)


def _extract_host_positional(argv, value_flags):
    """Return host-like positionals (ping/traceroute/nc/host), or ``None``."""
    pos = _positionals(argv[1:], value_flags)
    good = [p for p in pos if _looks_like_target(p)]
    return good if good else None


def _collect_url_tool(argv, target_flags, value_flags, use_positionals):
    """Generic extractor for URL/host-flag tools (curl, nikto, sqlmap, ...).

    ``target_flags`` name the options whose value is the target URL/host.
    ``value_flags`` are other options that consume a value (so their value is
    not mistaken for the URL). When ``use_positionals`` is set, a bare URL/host
    argument is also accepted.
    """
    args = argv[1:]
    hosts = []
    positionals = []
    i = 0
    n = len(args)
    while i < n:
        a = args[i]
        if a == "--":
            positionals.extend(args[i + 1 :])
            break
        if a.startswith("-") and a != "-":
            key, sep, inline = a.partition("=")
            if key in target_flags:
                val = inline if sep else (args[i + 1] if i + 1 < n else None)
                host = _host_from_url(val)
                if host and _looks_like_target(host):
                    hosts.append(host)
                i += 1 if sep else 2
                continue
            if key in value_flags:
                i += 1 if sep else 2
                continue
            i += 1
            continue
        positionals.append(a)
        i += 1

    if use_positionals:
        url_like = [p for p in positionals if "://" in p]
        for p in url_like if url_like else positionals:
            host = _host_from_url(p)
            if host and _looks_like_target(host):
                hosts.append(host)

    deduped = []
    for h in hosts:
        if h not in deduped:
            deduped.append(h)
    return deduped or None


_CURL_VALUE_FLAGS = frozenset(
    {"-H", "--header", "-d", "--data", "--data-raw", "--data-binary",
     "--data-urlencode", "-X", "--request", "-A", "--user-agent", "-e",
     "--referer", "-b", "--cookie", "-c", "--cookie-jar", "-o", "--output",
     "-u", "--user", "-F", "--form", "--form-string", "-T", "--upload-file",
     "-x", "--proxy", "-w", "--write-out", "-m", "--max-time",
     "--connect-timeout", "-r", "--range", "-E", "--cert", "--key", "--cacert",
     "-y", "-Y", "--retry", "--resolve", "--limit-rate", "-C", "--continue-at"}
)
_NIKTO_VALUE_FLAGS = frozenset(
    {"-p", "-port", "-o", "-output", "-F", "-Format", "-id", "-T", "-Tuning",
     "-useragent", "-vhost", "-timeout", "-Pause", "-config", "-Cgidirs",
     "-Display", "-maxtime", "-mutate", "-root", "-until"}
)
_SQLMAP_VALUE_FLAGS = frozenset(
    {"-r", "-d", "-g", "-c", "-l", "-m", "-x", "--data", "--cookie", "--headers",
     "--host", "--referer", "-A", "--user-agent", "-p", "--dbms", "--os",
     "--tamper", "--proxy", "--level", "--risk", "--threads", "--technique",
     "--dbms-cred", "--output-dir", "-t", "-s"}
)
_GOBUSTER_VALUE_FLAGS = frozenset(
    {"-w", "--wordlist", "-o", "--output", "-t", "--threads", "-s",
     "--status-codes", "-b", "--status-codes-blacklist", "-x", "--extensions",
     "-H", "--header", "-c", "--cookies", "-P", "--password", "-U",
     "--username", "-p", "--proxy", "--delay", "--timeout", "-a",
     "--useragent", "-r", "--resolver", "--pattern"}
)
_FFUF_VALUE_FLAGS = frozenset(
    {"-w", "-o", "-of", "-H", "-d", "-b", "-p", "-t", "-rate", "-timeout",
     "-mc", "-ms", "-ml", "-mr", "-mw", "-fc", "-fs", "-fl", "-fr", "-fw",
     "-X", "-replay-proxy", "-x", "-ac", "-acc", "-recursion-depth", "-maxtime",
     "-input-cmd", "-mode", "-ic"}
)
_WHATWEB_VALUE_FLAGS = frozenset(
    {"-i", "--input-file", "-a", "--aggression", "-u", "--user", "-U",
     "--user-agent", "-c", "--cookie", "-H", "--header", "-p", "--proxy",
     "--proxy-user", "-t", "--max-threads", "--wait", "--log-brief",
     "--log-verbose", "--log-xml", "--log-json", "--log-sql", "--log-mongo",
     "--log-object", "--log-errors", "--search", "--custom-plugin"}
)
_WFUZZ_VALUE_FLAGS = frozenset(
    {"-w", "-z", "-d", "-b", "-H", "-p", "-t", "-X", "-m", "-s", "-R", "-L",
     "--hc", "--hl", "--hw", "--hh", "--sc", "--sl", "--sw", "--sh", "--filter",
     "-o", "-f", "-c", "-T", "--req-delay", "--conn-delay", "-A", "--basic",
     "--ntlm", "--digest", "--follow"}
)


def _extract_curl(argv):
    return _collect_url_tool(argv, {"--url"}, _CURL_VALUE_FLAGS, True)


def _extract_nikto(argv):
    return _collect_url_tool(argv, {"-h", "-host", "-url"}, _NIKTO_VALUE_FLAGS, False)


def _extract_sqlmap(argv):
    return _collect_url_tool(argv, {"-u", "--url"}, _SQLMAP_VALUE_FLAGS, False)


def _extract_gobuster(argv):
    return _collect_url_tool(
        argv, {"-u", "--url", "-d", "--domain"}, _GOBUSTER_VALUE_FLAGS, False
    )


def _extract_ffuf(argv):
    return _collect_url_tool(argv, {"-u", "--url"}, _FFUF_VALUE_FLAGS, False)


def _extract_whatweb(argv):
    return _collect_url_tool(argv, set(), _WHATWEB_VALUE_FLAGS, True)


def _extract_wfuzz(argv):
    return _collect_url_tool(argv, {"-u", "--url"}, _WFUZZ_VALUE_FLAGS, True)


def _extract_ping(argv):
    return _extract_host_positional(argv, _PING_VALUE_FLAGS)


def _extract_traceroute(argv):
    return _extract_host_positional(argv, _TRACEROUTE_VALUE_FLAGS)


def _extract_nc(argv):
    return _extract_host_positional(argv, _NC_VALUE_FLAGS)


def _extract_host(argv):
    return _extract_host_positional(argv, _HOST_VALUE_FLAGS)


_DIG_TYPES = frozenset(
    {"A", "AAAA", "ANY", "MX", "NS", "TXT", "SOA", "CNAME", "PTR", "SRV", "CAA",
     "DS", "DNSKEY", "NAPTR", "AXFR", "IXFR", "HINFO", "TLSA", "SSHFP", "SPF",
     "RRSIG", "NSEC", "NSEC3", "DNAME", "CDS", "CDNSKEY", "LOC"}
)
_DIG_CLASSES = frozenset({"IN", "CH", "HS", "CHAOS", "NONE", "ANY"})
_DIG_VALUE_FLAGS = frozenset({"-t", "-c", "-p", "-b", "-k", "-y"})


def _extract_dig(argv):
    args = argv[1:]
    targets = []
    i = 0
    n = len(args)
    while i < n:
        a = args[i]
        if a.startswith("@"):
            server = a[1:]
            if server:
                targets.append(server)
            i += 1
            continue
        if a in ("-x", "-q") and i + 1 < n:
            # -x: reverse lookup of an address; -q: explicit query name.
            targets.append(args[i + 1])
            i += 2
            continue
        if a.startswith("+"):
            i += 1
            continue
        if a.startswith("-") and a != "-":
            key = a.split("=", 1)[0]
            if key in _DIG_VALUE_FLAGS and "=" not in a:
                i += 2
            else:
                i += 1
            continue
        if a.upper() in _DIG_TYPES or a.upper() in _DIG_CLASSES:
            i += 1
            continue
        targets.append(a)
        i += 1
    good = [t for t in targets if _looks_like_target(t)]
    return good if good else None


def _extract_openssl(argv):
    # Only the s_client subcommand reaches the network in a way we can bound;
    # any other openssl use (genrsa, x509, ...) cannot be scope-checked, so we
    # refuse it rather than pass it through.
    args = argv[1:]
    if not args or args[0] != "s_client":
        return None
    rest = args[1:]
    host = None
    i = 0
    n = len(rest)
    while i < n:
        a = rest[i]
        if a == "-connect" and i + 1 < n:
            host = _split_hostport(rest[i + 1])
            i += 2
            continue
        if a.startswith("-connect="):
            host = _split_hostport(a.split("=", 1)[1])
            i += 1
            continue
        if a == "-host" and i + 1 < n:
            host = rest[i + 1]
            i += 2
            continue
        i += 1
    if host and _looks_like_target(host):
        return [host]
    return None


_EXTRACTORS = {
    "nmap": _extract_nmap,
    "curl": _extract_curl,
    "nikto": _extract_nikto,
    "sqlmap": _extract_sqlmap,
    "dig": _extract_dig,
    "host": _extract_host,
    "nc": _extract_nc,
    "ncat": _extract_nc,
    "openssl": _extract_openssl,
    "ping": _extract_ping,
    "traceroute": _extract_traceroute,
    "gobuster": _extract_gobuster,
    "ffuf": _extract_ffuf,
    "whatweb": _extract_whatweb,
    "wfuzz": _extract_wfuzz,
}

# The set of argv0 basenames classified as network tools.
KNOWN_NETWORK_TOOLS = frozenset(_EXTRACTORS)


def _tool_name(argv0):
    return os.path.basename(argv0).lower()


def extract_targets(argv):
    """Return the network targets of ``argv``.

    - ``[]``    — ``argv0`` is not a known network tool (the command is local).
    - ``list``  — a known network tool whose target(s) parsed.
    - ``None``  — a known network tool whose target could not be parsed with
      confidence (the caller must refuse; never pass such a command through).
    """
    if not argv:
        return []
    extractor = _EXTRACTORS.get(_tool_name(argv[0]))
    if extractor is None:
        return []
    return extractor(argv)


# ==========================================================================
# Host protection
# ==========================================================================
# Flags whose argument is an output/working path we must keep under the roots.
# ``-w`` is included per the task's host-protection contract; its meaning varies
# by tool (wordlist, timeout, write-out format), so this check is best-effort.
OUTPUT_FLAGS = frozenset({"-o", "-oN", "-oX", "-oG", "-oA", "--output", "-w"})

SUDO_VALUE_FLAGS = frozenset(
    {"-u", "--user", "-g", "--group", "-p", "--prompt", "-C", "--close-from",
     "-R", "--chroot", "-T", "--command-timeout", "-D", "--chdir", "-U",
     "--other-user", "-h", "--host"}
)


def _within_roots(real_path, real_roots):
    """True if ``real_path`` equals or sits beneath one of ``real_roots``."""
    for root in real_roots:
        if real_path == root or real_path.startswith(root + os.sep):
            return True
    return False


def _bad_output_path(argv, real_roots):
    """Return the first output-flag path that escapes ``real_roots``, else ``None``.

    Both ``-o path`` and ``-o=path`` / ``--output=path`` forms are recognized.
    Paths are resolved with :func:`os.path.realpath` (relative to the cwd).
    """
    i = 0
    n = len(argv)
    while i < n:
        tok = argv[i]
        value = None
        if tok in OUTPUT_FLAGS:
            if i + 1 < n:
                value = argv[i + 1]
            i += 2
        elif "=" in tok and tok.split("=", 1)[0] in OUTPUT_FLAGS:
            value = tok.split("=", 1)[1]
            i += 1
        else:
            i += 1
            continue
        if value is None or value == "":
            continue
        real = os.path.realpath(value)
        if not _within_roots(real, real_roots):
            return value
    return None


def _strip_sudo(argv):
    """Return the wrapped command from a ``sudo [options] cmd ...`` invocation."""
    args = argv[1:]
    i = 0
    n = len(args)
    while i < n:
        a = args[i]
        if a == "--":
            i += 1
            break
        if a.startswith("-") and a != "-":
            if a in SUDO_VALUE_FLAGS:
                i += 2
            else:
                i += 1
            continue
        break
    return args[i:]


# ==========================================================================
# check_command
# ==========================================================================
def _decision(ok, reason, kind, targets):
    return {"ok": ok, "reason": reason, "kind": kind, "targets": list(targets)}


def check_command(argv, scope, roots, runs_dir, allow_sudo):
    """Validate one proposed command.

    Returns a ``Decision`` dict ``{"ok", "reason", "kind", "targets"}`` where
    ``kind`` is ``"local"`` or ``"network"``. The checks run in the order the
    security model requires:

    1. **Host protection** — ``sudo`` is refused unless ``allow_sudo`` (then the
       wrapped command is re-validated), and any output-flag path must resolve
       under ``roots ∪ runs_dir``.
    2. **Classification / extraction** — :func:`extract_targets`. A known network
       tool whose target will not parse is refused (never passed through).
    3. **Scope** — for a network command, every target name **and** every
       resolved IP must be :func:`host_in_scope`.
    """
    if not argv:
        return _decision(False, "empty command", "local", [])

    # --- Host protection: sudo -------------------------------------------
    if _tool_name(argv[0]) == "sudo":
        if not allow_sudo:
            return _decision(
                False, "sudo is not permitted (allow_sudo is disabled)", "local", []
            )
        inner = _strip_sudo(argv)
        if not inner:
            return _decision(False, "sudo with no command to run", "local", [])
        return check_command(inner, scope, roots, runs_dir, allow_sudo)

    kind = "network" if _tool_name(argv[0]) in KNOWN_NETWORK_TOOLS else "local"

    # --- Host protection: write paths ------------------------------------
    real_roots = [os.path.realpath(r) for r in roots]
    if runs_dir:
        real_roots.append(os.path.realpath(runs_dir))
    bad = _bad_output_path(argv, real_roots)
    if bad is not None:
        return _decision(
            False,
            "refusing to write outside the allowed roots: {}".format(bad),
            kind,
            [],
        )

    # --- Classification / extraction -------------------------------------
    targets = extract_targets(argv)
    if targets is None:
        return _decision(
            False,
            "refusing: '{}' is a network tool but its target could not be "
            "parsed".format(_tool_name(argv[0])),
            "network",
            [],
        )
    if not targets:
        return _decision(True, "local command", "local", [])

    # --- Scope: every name and every resolved IP must be in scope --------
    if scope.is_empty:
        return _decision(
            False, "refusing: the scope is empty, so nothing is authorized",
            "network", targets,
        )

    for target in targets:
        if _as_network(target) is not None:
            # An IP or CIDR literal: check it directly, no resolution needed.
            if not host_in_scope(target, scope):
                return _decision(
                    False, "target {} is not in scope".format(target),
                    "network", targets,
                )
            continue
        # A name: the name itself must be in scope...
        if not host_in_scope(target, scope):
            return _decision(
                False, "host '{}' is not in scope".format(target),
                "network", targets,
            )
        # ...and so must every address it resolves to.
        ips = resolve(target)
        if not ips:
            return _decision(
                False,
                "refusing: could not resolve '{}' to verify it is in "
                "scope".format(target),
                "network", targets,
            )
        for ip in ips:
            if not host_in_scope(ip, scope):
                return _decision(
                    False,
                    "'{}' resolves to {}, which is not in scope".format(target, ip),
                    "network", targets,
                )

    return _decision(True, "all targets in scope", "network", targets)

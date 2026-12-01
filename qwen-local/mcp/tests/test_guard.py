"""Tests for the qwen-local command validator (``guard.py``).

Run with::

    cd qwen-local/mcp && python3 -m unittest discover -s tests -p 'test_*.py'

The validator is the security-sensitive core of the plugin, so the scope,
target-extraction and host-protection rules each have focused coverage here,
including the "refuse when a network tool's target cannot be parsed" path.
"""

import hashlib
import os
import tempfile
import unittest

import guard


def _write_scope(lines):
    """Write ``lines`` to a temp file and return its path (caller unlinks)."""
    handle = tempfile.NamedTemporaryFile(
        "w", suffix=".txt", delete=False, encoding="utf-8"
    )
    handle.write("\n".join(lines))
    handle.close()
    return handle.name


class _ScopeMixin(unittest.TestCase):
    """Base class giving tests a scope built from literal entries."""

    def scope(self, *lines):
        path = _write_scope(list(lines))
        self.addCleanup(lambda: os.path.exists(path) and os.unlink(path))
        return guard.load_scope(path)


# --------------------------------------------------------------------------
# load_scope
# --------------------------------------------------------------------------
class LoadScopeTest(unittest.TestCase):
    def test_scope_sha256(self):
        content = "10.0.0.0/24\n.lab.test\n"
        handle = tempfile.NamedTemporaryFile(
            "w", suffix=".txt", delete=False, encoding="utf-8"
        )
        handle.write(content)
        handle.close()
        self.addCleanup(os.unlink, handle.name)

        scope = guard.load_scope(handle.name)
        expected = hashlib.sha256(content.encode("utf-8")).hexdigest()
        self.assertEqual(scope.sha256, expected)
        self.assertFalse(scope.is_empty)
        self.assertEqual(scope.entries, ["10.0.0.0/24", ".lab.test"])

    def test_scope_ignores_comments_and_blanks(self):
        path = _write_scope(["# a comment", "", "   ", "10.0.0.0/24", "  # trailing"])
        self.addCleanup(os.unlink, path)
        scope = guard.load_scope(path)
        self.assertEqual(scope.entries, ["10.0.0.0/24"])
        self.assertFalse(scope.is_empty)

    def test_missing_file_is_empty(self):
        scope = guard.load_scope("/no/such/scope/file.txt")
        self.assertTrue(scope.is_empty)
        self.assertEqual(scope.entries, [])

    def test_empty_file_is_empty(self):
        path = _write_scope(["# only comments", ""])
        self.addCleanup(os.unlink, path)
        scope = guard.load_scope(path)
        self.assertTrue(scope.is_empty)


# --------------------------------------------------------------------------
# host_in_scope
# --------------------------------------------------------------------------
class HostInScopeTest(_ScopeMixin):
    def test_ip_in_cidr(self):
        scope = self.scope("10.0.0.0/24")
        self.assertTrue(guard.host_in_scope("10.0.0.5", scope))
        self.assertFalse(guard.host_in_scope("10.0.1.5", scope))

    def test_ip_exact_entry(self):
        scope = self.scope("203.0.113.9")
        self.assertTrue(guard.host_in_scope("203.0.113.9", scope))
        self.assertFalse(guard.host_in_scope("203.0.113.10", scope))

    def test_cidr_target_subset(self):
        scope = self.scope("10.0.0.0/8")
        self.assertTrue(guard.host_in_scope("10.0.0.0/24", scope))
        self.assertFalse(guard.host_in_scope("11.0.0.0/24", scope))

    def test_name_exact(self):
        scope = self.scope("target.test")
        self.assertTrue(guard.host_in_scope("target.test", scope))
        self.assertFalse(guard.host_in_scope("a.target.test", scope))

    def test_name_subdomain(self):
        scope = self.scope(".lab.test")
        self.assertTrue(guard.host_in_scope("a.lab.test", scope))
        self.assertTrue(guard.host_in_scope("deep.nested.lab.test", scope))
        self.assertTrue(guard.host_in_scope("lab.test", scope))
        self.assertFalse(guard.host_in_scope("evil.test", scope))
        self.assertFalse(guard.host_in_scope("notlab.test", scope))

    def test_name_case_insensitive(self):
        scope = self.scope(".Lab.Test")
        self.assertTrue(guard.host_in_scope("A.LAB.TEST", scope))

    def test_empty_scope_blocks(self):
        scope = self.scope()
        self.assertFalse(guard.host_in_scope("10.0.0.5", scope))
        self.assertFalse(guard.host_in_scope("anything.test", scope))

    def test_name_entry_does_not_match_ip(self):
        scope = self.scope("target.test")
        self.assertFalse(guard.host_in_scope("10.0.0.5", scope))


# --------------------------------------------------------------------------
# extract_targets — per tool
# --------------------------------------------------------------------------
class ExtractTargetsTest(unittest.TestCase):
    def test_local_command_returns_empty(self):
        self.assertEqual(guard.extract_targets(["cat", "/etc/hosts"]), [])
        self.assertEqual(guard.extract_targets(["python3", "x.py"]), [])
        self.assertEqual(guard.extract_targets([]), [])

    def test_argv0_path_is_stripped(self):
        self.assertEqual(
            guard.extract_targets(["/usr/bin/curl", "http://10.0.0.5/"]), ["10.0.0.5"]
        )

    def test_nmap(self):
        self.assertEqual(
            guard.extract_targets(["nmap", "-sV", "-p", "80", "scanme.test"]),
            ["scanme.test"],
        )
        self.assertEqual(
            guard.extract_targets(["nmap", "-oN", "out.txt", "10.0.0.0/24"]),
            ["10.0.0.0/24"],
        )
        self.assertEqual(
            guard.extract_targets(["nmap", "10.0.0.1", "10.0.0.2"]),
            ["10.0.0.1", "10.0.0.2"],
        )

    def test_curl(self):
        self.assertEqual(
            guard.extract_targets(["curl", "https://api.test/v1/x"]), ["api.test"]
        )
        self.assertEqual(
            guard.extract_targets(
                ["curl", "-s", "-H", "Host: x", "-o", "out", "http://10.0.0.5:8080/p"]
            ),
            ["10.0.0.5"],
        )
        self.assertEqual(guard.extract_targets(["curl", "example.test"]), ["example.test"])

    def test_nikto(self):
        self.assertEqual(
            guard.extract_targets(["nikto", "-h", "https://web.test"]), ["web.test"]
        )
        self.assertEqual(
            guard.extract_targets(["nikto", "-host", "10.0.0.5", "-port", "443"]),
            ["10.0.0.5"],
        )

    def test_sqlmap(self):
        self.assertEqual(
            guard.extract_targets(["sqlmap", "-u", "http://shop.test/item?id=1"]),
            ["shop.test"],
        )
        self.assertEqual(
            guard.extract_targets(["sqlmap", "--url=https://shop.test/x", "--batch"]),
            ["shop.test"],
        )

    def test_dig(self):
        self.assertEqual(guard.extract_targets(["dig", "example.test"]), ["example.test"])
        self.assertEqual(
            guard.extract_targets(["dig", "@8.8.8.8", "example.test", "A"]),
            ["8.8.8.8", "example.test"],
        )
        self.assertEqual(guard.extract_targets(["dig", "-x", "10.0.0.5"]), ["10.0.0.5"])

    def test_host(self):
        self.assertEqual(
            guard.extract_targets(["host", "-t", "MX", "mail.test"]), ["mail.test"]
        )
        self.assertEqual(
            guard.extract_targets(["host", "name.test", "ns.test"]),
            ["name.test", "ns.test"],
        )

    def test_nc_and_ncat(self):
        self.assertEqual(guard.extract_targets(["nc", "10.0.0.5", "4444"]), ["10.0.0.5"])
        self.assertEqual(
            guard.extract_targets(["ncat", "-v", "-w", "3", "host.test", "80"]),
            ["host.test"],
        )
        self.assertEqual(
            guard.extract_targets(["nc", "-p", "9000", "target.test", "22"]),
            ["target.test"],
        )

    def test_openssl_s_client(self):
        self.assertEqual(
            guard.extract_targets(["openssl", "s_client", "-connect", "mail.test:443"]),
            ["mail.test"],
        )
        self.assertEqual(
            guard.extract_targets(
                ["openssl", "s_client", "-connect", "[2001:db8::1]:443"]
            ),
            ["2001:db8::1"],
        )

    def test_ping_and_traceroute(self):
        self.assertEqual(guard.extract_targets(["ping", "-c", "3", "host.test"]), ["host.test"])
        self.assertEqual(
            guard.extract_targets(["traceroute", "-m", "10", "host.test", "60"]),
            ["host.test"],
        )

    def test_gobuster(self):
        self.assertEqual(
            guard.extract_targets(
                ["gobuster", "dir", "-u", "http://web.test", "-w", "/usr/share/wl.txt"]
            ),
            ["web.test"],
        )
        self.assertEqual(
            guard.extract_targets(["gobuster", "dns", "-d", "corp.test", "-w", "wl.txt"]),
            ["corp.test"],
        )

    def test_ffuf(self):
        self.assertEqual(
            guard.extract_targets(
                ["ffuf", "-u", "http://web.test/FUZZ", "-w", "wl.txt"]
            ),
            ["web.test"],
        )

    def test_whatweb(self):
        self.assertEqual(
            guard.extract_targets(["whatweb", "https://web.test"]), ["web.test"]
        )

    def test_wfuzz(self):
        self.assertEqual(
            guard.extract_targets(
                ["wfuzz", "-w", "wl.txt", "-u", "http://web.test/FUZZ"]
            ),
            ["web.test"],
        )
        self.assertEqual(
            guard.extract_targets(
                ["wfuzz", "-w", "wl.txt", "http://web.test/FUZZ"]
            ),
            ["web.test"],
        )

    # --- refuse-when-unparseable (None) paths -----------------------------
    def test_nmap_no_target_is_none(self):
        self.assertIsNone(guard.extract_targets(["nmap", "-sV", "-p", "80"]))
        self.assertIsNone(guard.extract_targets(["nmap", "-iL", "targets.txt"]))

    def test_curl_no_url_is_none(self):
        self.assertIsNone(guard.extract_targets(["curl", "-X", "POST", "-d", "x"]))

    def test_openssl_non_sclient_is_none(self):
        self.assertIsNone(guard.extract_targets(["openssl", "genrsa", "-out", "k.pem"]))

    def test_nc_listener_is_none(self):
        self.assertIsNone(guard.extract_targets(["nc", "-l", "4444"]))

    def test_nikto_no_host_is_none(self):
        self.assertIsNone(guard.extract_targets(["nikto", "-port", "443"]))


# --------------------------------------------------------------------------
# check_command
# --------------------------------------------------------------------------
class CheckCommandTest(_ScopeMixin):
    def setUp(self):
        self.root = tempfile.mkdtemp(prefix="guard-root-")
        self.runs = tempfile.mkdtemp(prefix="guard-runs-")
        self.addCleanup(self._cleanup_dirs)

    def _cleanup_dirs(self):
        for d in (self.root, self.runs):
            for name in os.listdir(d):
                os.unlink(os.path.join(d, name))
            os.rmdir(d)

    def check(self, argv, scope, allow_sudo=False):
        return guard.check_command(
            argv, scope, [self.root], self.runs, allow_sudo
        )

    def patch_resolve(self, mapping):
        orig = guard.resolve
        guard.resolve = lambda host: mapping.get(host, [])
        self.addCleanup(setattr, guard, "resolve", orig)

    def test_local_command_allowed(self):
        path = os.path.join(self.root, "notes.txt")
        with open(path, "w") as fh:
            fh.write("hello")
        scope = self.scope("10.0.0.0/24")
        dec = self.check(["cat", path], scope)
        self.assertTrue(dec["ok"])
        self.assertEqual(dec["kind"], "local")
        self.assertEqual(dec["targets"], [])

    def test_empty_scope_blocks(self):
        scope = self.scope()  # empty
        dec = self.check(["nmap", "10.0.0.5"], scope)
        self.assertFalse(dec["ok"])
        self.assertEqual(dec["kind"], "network")

    def test_in_scope_ip_allowed(self):
        scope = self.scope("10.0.0.0/24")
        dec = self.check(["curl", "http://10.0.0.5/"], scope)
        self.assertTrue(dec["ok"])
        self.assertEqual(dec["kind"], "network")
        self.assertEqual(dec["targets"], ["10.0.0.5"])

    def test_resolve_out_of_scope_refused(self):
        # The NAME is in scope, but it resolves to an IP that is not.
        self.patch_resolve({"target.test": ["203.0.113.9"]})
        scope = self.scope("target.test", "10.0.0.0/24")
        dec = self.check(["curl", "http://target.test/"], scope)
        self.assertFalse(dec["ok"])
        self.assertEqual(dec["kind"], "network")
        self.assertIn("203.0.113.9", dec["reason"])

    def test_resolve_in_scope_name_allowed(self):
        self.patch_resolve({"target.test": ["10.0.0.42"]})
        scope = self.scope("target.test", "10.0.0.0/24")
        dec = self.check(["curl", "http://target.test/"], scope)
        self.assertTrue(dec["ok"])
        self.assertEqual(dec["kind"], "network")

    def test_names_only_scope_needs_ip_match(self):
        # Names-only scope authorizes nothing unless the resolved IP matches too.
        self.patch_resolve({"target.test": ["203.0.113.9"]})
        scope = self.scope("target.test")
        dec = self.check(["curl", "http://target.test/"], scope)
        self.assertFalse(dec["ok"])
        self.assertEqual(dec["kind"], "network")

    def test_unresolvable_name_refused(self):
        self.patch_resolve({})  # resolve returns [] for everything
        scope = self.scope("target.test", "10.0.0.0/24")
        dec = self.check(["curl", "http://target.test/"], scope)
        self.assertFalse(dec["ok"])
        self.assertEqual(dec["kind"], "network")

    def test_unextractable_target_refused(self):
        scope = self.scope("10.0.0.0/24")
        self.assertIsNone(guard.extract_targets(["nmap", "-sV", "-p", "80"]))
        dec = self.check(["nmap", "-sV", "-p", "80"], scope)
        self.assertFalse(dec["ok"])
        self.assertEqual(dec["kind"], "network")

    def test_host_protection(self):
        scope = self.scope("10.0.0.0/24")

        # sudo refused when allow_sudo is False...
        denied = self.check(["sudo", "nmap", "10.0.0.5"], scope, allow_sudo=False)
        self.assertFalse(denied["ok"])

        # ...and the wrapped command is validated when allow_sudo is True.
        allowed = self.check(["sudo", "nmap", "10.0.0.5"], scope, allow_sudo=True)
        self.assertTrue(allowed["ok"])
        self.assertEqual(allowed["kind"], "network")

        # Writing outside roots ∪ runs_dir is refused.
        bad = self.check(
            ["nmap", "-oN", "/etc/evil.txt", "10.0.0.5"], scope, allow_sudo=False
        )
        self.assertFalse(bad["ok"])

        # Writing under a root is allowed.
        good_out = os.path.join(self.root, "scan.txt")
        good = self.check(["nmap", "-oN", good_out, "10.0.0.5"], scope)
        self.assertTrue(good["ok"])

    def test_sudo_allow_rechecks_wrapped_local(self):
        path = os.path.join(self.root, "f.txt")
        with open(path, "w") as fh:
            fh.write("x")
        scope = self.scope("10.0.0.0/24")
        dec = self.check(["sudo", "-u", "root", "cat", path], scope, allow_sudo=True)
        self.assertTrue(dec["ok"])
        self.assertEqual(dec["kind"], "local")

    def test_write_under_runs_dir_allowed(self):
        scope = self.scope("10.0.0.0/24")
        out = os.path.join(self.runs, "scan.txt")
        dec = self.check(["nmap", "-oN", out, "10.0.0.5"], scope)
        self.assertTrue(dec["ok"])


if __name__ == "__main__":
    unittest.main()

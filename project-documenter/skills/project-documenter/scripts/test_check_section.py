"""Tests for check_section.py."""
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from tests.helpers import SCRIPTS

SCRIPT = SCRIPTS / "check_section.py"
APP = 'def main():\n    host = "10.1.2.3"\n    user = "ana@corp.com"\n    return host\n'


def words(n):
    return " ".join(["word"] * (n - 1)) + " end."


class CheckCase(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.repo = Path(self._tmp.name)
        self.doc = self.repo / "docs/project-docs/technical"
        for d in ("sections", "diagrams", "images"):
            (self.doc / d).mkdir(parents=True)
        (self.repo / "src").mkdir()
        (self.repo / "src/app.py").write_text(APP)

    def check(self, text, profile="technical", name="01-a.tex"):
        path = self.doc / "sections" / name
        path.write_text(text, encoding="utf-8")
        r = subprocess.run([sys.executable, str(SCRIPT), "--repo", str(self.repo), "--profile", profile, str(path)],
                           capture_output=True, text=True)
        self.assertIn(r.returncode, (0, 1), r.stderr)
        result = json.loads(r.stdout)
        result["exit"] = r.returncode
        return result

    def messages(self, result, key):
        return " | ".join(i["message"] for i in result[key])


class ReferenceTest(CheckCase):
    def test_clean_section_passes(self):
        r = self.check("\\section{A}\nThe entry point is \\src{src/app.py}{1-4}, in \\src{src}{}.\n")
        self.assertEqual((r["exit"], r["refs"], r["excerpts"], r["sensitive"]), (0, [], [], []))

    def test_missing_path_and_out_of_range_line(self):
        r = self.check("\\section{A}\n\\src{src/nope.py}{1}\n\\src{src/app.py}{3-9}\n")
        self.assertEqual([i["line"] for i in r["refs"]], [2, 3])
        self.assertIn("src/nope.py", self.messages(r, "refs"))
        self.assertIn("4 lines", self.messages(r, "refs"))
        self.assertEqual(r["exit"], 1)

    def test_path_outside_the_repository_is_an_error(self):
        self.assertEqual(len(self.check("\\src{../../etc/passwd}{1}\n")["refs"]), 1)

    def test_missing_diagram_or_image(self):
        r = self.check("\\diagram{ghost}{G}\n\\image{ghost.png}{G}\n")
        self.assertEqual(len(r["refs"]), 2)

    def test_excerpt_must_match_source(self):
        good = "\\begin{codeblock}{python}{src/app.py}{1-2}\ndef main():\n    host = \"10.1.2.3\"\n\\end{codeblock}\n"
        self.assertEqual(self.check(good)["excerpts"], [])
        r = self.check(good.replace("def main", "def maim"))
        self.assertEqual(len(r["excerpts"]), 1)
        self.assertIn("def main():", self.messages(r, "excerpts"))

    def test_excerpt_can_be_dedented_but_not_shortened(self):
        self.assertEqual(self.check("\\begin{codeblock}{python}{src/app.py}{4}\nreturn host\n\\end{codeblock}\n")["excerpts"], [])
        self.assertEqual(len(self.check("\\begin{codeblock}{python}{src/app.py}{3-4}\nreturn host\n\\end{codeblock}\n")["excerpts"]), 1)

    def test_excerpt_accepts_redaction_marker(self):
        for marker in ("<redacted>", "<removido>"):
            r = self.check(f"\\begin{{codeblock}}{{python}}{{src/app.py}}{{3}}\n    user = \"{marker}\"\n\\end{{codeblock}}\n")
            self.assertEqual((r["excerpts"], r["sensitive"]), ([], []))


class SensitiveTest(CheckCase):
    def test_overview_rejects_private_ip_and_internal_host(self):
        for value in ("10.1.2.3", "172.20.0.9", "192.168.1.10", "build01.corp.local"):
            self.assertEqual(len(self.check(f"The server is {value}.\n", "overview")["sensitive"]), 1, value)

    def test_technical_accepts_private_ip(self):
        self.assertEqual(self.check("The server is 10.1.2.3, build01.corp.local.\n")["sensitive"], [])

    def test_public_ip_ranges_near_private_ones_pass(self):
        self.assertEqual(self.check("Use 172.32.0.1 or 11.0.0.1 or version 10.2.\n", "overview")["sensitive"], [])

    def test_people_and_keys_rejected_in_both(self):
        for value in ("ana@corp.com", "ssh deploy@10.0.0.5", "-----BEGIN OPENSSH PRIVATE KEY-----", "ghp_" + "a1B2" * 9,
                      "AKIA" + "ABCD1234" * 2, 'password = "hunter22"', "/home/ana/project"):
            for profile in ("technical", "overview"):
                found = self.check(f"\\begin{{shell}}\n{value}\n\\end{{shell}}\n", profile)["sensitive"]
                self.assertTrue(found, value)

    SECRETS = {   # line: the value that must not appear in the report. The values are made up.
        "POSTGRES_PASSWORD: Sup3rS3cret99": "Sup3rS3cret99",
        "      DB_PASSWORD=correcthorse": "correcthorse",
        "export API_TOKEN=abcd1234efgh && ./run": "abcd1234efgh",
        "  - REDIS_PASSWORD=hunter22": "hunter22",
        "aws_secret_access_key = wJalrXUtnFEMI/K7MDENG/bPxRfiCY": "wJalrXUtnFEMI",
        "password: Sup3rS3cret99": "Sup3rS3cret99",
        "Authorization: Bearer abc123def456ghi789": "abc123def456",
        "curl -H 'Authorization: Basic YWRtaW46c2VjcmV0'": "YWRtaW46",
        "mysql -h db -u root -pSup3rS3cret app": "Sup3rS3cret",
        "sshpass -p Sup3rS3cret ssh host": "Sup3rS3cret",
        "tool --password=Sup3rS3cret": "Sup3rS3cret",
        "sk_live_" + "a1B2" * 6: "a1B2a1B2",
        "AIza" + "a1B2" * 9: "a1B2a1B2",
        "npm_" + "a1B2" * 9: "a1B2a1B2",
        "postgres://admin:Sup3rS3cret@db/app": "Sup3rS3cret",
        "postgres://admin:Sup3r!S3cret!@db/app": "S3cret",
        "redis://:Sup3rS3cret@cache:6379/0": "Sup3rS3cret",
    }

    def test_common_secret_formats_are_found_and_not_echoed(self):
        for line, value in self.SECRETS.items():
            r = self.check(f"\\begin{{shell}}\n{line}\n\\end{{shell}}\n")
            self.assertTrue(r["sensitive"], line)
            self.assertNotIn(value, json.dumps(r["sensitive"]), line)

    def test_text_and_code_about_secrets_pass(self):
        for line in ("POSTGRES_PASSWORD: ${DB_PASSWORD}", "DB_PASSWORD=$DB_PASSWORD", "API_TOKEN=<redacted>", "API_TOKEN=changeme",
                     "PASSWORD: required", "TOKEN: read from the environment", "MAX_TOKENS=4096", "TOKEN_TTL=3600", "MAX_TOKEN=8192",
                     "SECRET_FILE=/run/secrets/db", "password: str", "password: str = None", "token = get_token(user1234)",
                     "token = config.token12345", "secret = os.environ['X']", "The token: 2 minutes after the login.",
                     "basic authentication and bearer authentication", "tool --token TOKEN", "The option --password is optional.",
                     "mysql -u root -p app", "docker run -p 8080:80 mysql", "postgres://user:password@localhost/db",
                     "https://example.com:8080/a@b", "token_count = 12345678"):
            self.assertEqual(self.check(f"\\begin{{shell}}\n{line}\n\\end{{shell}}\n")["sensitive"], [], line)

    def test_secret_values_are_not_echoed(self):
        self.assertNotIn("a1B2a1B2", self.messages(self.check("ghp_" + "a1B2" * 9 + "\n"), "sensitive"))

    def test_harmless_lookalikes_pass(self):
        for value in ("git@github.com:org/repo", "user@example.com", "actions/checkout@v4", "react@18.2.0", "getty@tty1.service",
                      "@app.route", "token = get_token()", "/home/user/project", 'password = "<redacted>"'):
            self.assertEqual(self.check(f"\\begin{{shell}}\n{value}\n\\end{{shell}}\n", "overview")["sensitive"], [], value)

    def test_diagram_sources_are_scanned(self):
        (self.doc / "diagrams/net.dot").write_text('digraph { a [label="192.168.0.4"] }')
        r = self.check("\\diagram{net}{Network}\n", "overview")
        self.assertIn("diagrams/net.dot", self.messages(r, "sensitive"))


class StyleTest(CheckCase):
    def style(self, text, name="01-a.tex"):
        return self.check(text, name=name)["style"]

    def test_sentence_limits(self):
        self.assertEqual(self.style(words(25))["over_limit"], 0)
        self.assertEqual(self.style(words(26))["over_limit"], 1)
        steps = "\\begin{steps}\n\\item %s\n\\end{steps}\n"
        self.assertEqual(self.style(steps % words(20))["over_limit"], 0)
        self.assertEqual(self.style(steps % words(21))["over_limit"], 1)

    def test_ratio_above_ten_percent_fails(self):
        self.assertEqual(self.check(" ".join([words(5)] * 9 + [words(30)]))["exit"], 0)
        self.assertEqual(self.check(" ".join([words(5)] * 8 + [words(30)]))["exit"], 1)

    def test_longest_sentences_are_listed(self):
        longest = self.style("Short one.\n\n" + words(30))["longest"][0]
        self.assertEqual((longest["line"], longest["words"], longest["limit"]), (3, 30, 25))

    def test_one_very_long_sentence_fails_alone(self):
        short = " ".join([words(5)] * 20)
        ok, bad = self.check(short + " " + words(40)), self.check(short + " " + words(41))
        self.assertEqual((ok["exit"], ok["style"]["over_limit"], ok["style"]["longest"]), (0, 1, []))
        self.assertEqual((bad["exit"], len(bad["style"]["longest"])), (1, 1))

    def test_line_numbers_after_a_diagram_and_a_heading(self):
        text = "\\section{A}\n\\diagram{x}{Caption\nin two lines}\n\\subsection{B}\n\n" + words(41)
        self.assertEqual(self.style(text)["longest"][0]["line"], 6)

    def test_what_ends_a_sentence(self):
        self.assertEqual(self.style("It reads config.yaml, e.g. on version 1.2.3 of the app. Then it stops.")["sentences"], 2)

    def test_code_headings_tables_and_commands_do_not_count(self):
        text = ("\\section{" + words(30) + "}\n\\label{sec:a}\n\\diagram{x}{" + words(30) + "}\n"
                "\\begin{longtable}{ll}\n" + words(30) + " & b \\\\\n\\end{longtable}\n"
                "\\begin{shell}\n" + words(40) + "\n\\end{shell}\n% " + words(30) + "\nOne \\emph{short} sentence.\n")
        style = self.style(text)
        self.assertEqual((style["sentences"], style["over_limit"]), (1, 0))

    def test_reference_and_inline_code_count_as_one_word(self):
        text = " ".join(["word"] * 23) + " \\src{a/b.py}{1-2} \\texttt{npm run build now}."
        self.assertEqual(self.style(text)["over_limit"], 0)


class MarkdownTest(CheckCase):
    def md(self, text, profile="technical"):
        return self.check(text, profile, "01-a.md")

    def test_refs_excerpts_and_limits(self):
        good = ("# Title\n\nSee [src/app.py:1-2](../../../../src/app.py#L1-L2).\n\n1. " + words(20) + "\n\n"
                "Source: [src/app.py:1](../../../../src/app.py#L1)\n\n```python\ndef main():\n```\n")
        r = self.md(good)
        self.assertEqual((r["exit"], r["refs"], r["excerpts"]), (0, [], []))
        self.assertEqual(self.md(good.replace("1. word", "1. one more word"))["style"]["over_limit"], 1)
        self.assertEqual(len(self.md(good.replace("def main", "def maim"))["excerpts"]), 1)
        self.assertEqual(len(self.md(good.replace("1-2]", "1-99]").replace("#L1-L2", "#L1-L99"))["refs"]), 1)

    def test_label_must_match_the_link(self):
        r = self.md("See [src/app.py:1-4](../../../../src/app.py#L1-L2).\n")
        self.assertEqual(len(r["refs"]), 1)

    def test_broken_link_or_image(self):
        (self.doc / "diagrams/flow.dot").write_text("digraph { a }")
        self.assertEqual(self.md("![Flow](../diagrams/flow.svg) and [site](https://example.com)\n")["refs"], [])
        r = self.md("[b](02-b.md) ![x](../images/x.png) [c](../../../../src/c.py)\n")
        self.assertEqual(len(r["refs"]), 3)

    def test_tables_alerts_and_mermaid(self):
        text = ("| " + words(30) + " | b |\n|---|---|\n\n> [!NOTE]\n> **Queue**\n>\n> A short sentence.\n\n"
                "```mermaid\nsequenceDiagram\n  A->>B: " + words(40) + "\n```\n")
        style = self.md(text)["style"]
        self.assertEqual(style["over_limit"], 0)


if __name__ == "__main__":
    unittest.main()

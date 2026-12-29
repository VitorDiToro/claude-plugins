#!/usr/bin/env python3
"""Check what a machine can check in one section: references, excerpts, sensitive data and sentence length.

Usage: python3 check_section.py --repo REPO --profile technical|overview SECTION(.tex|.md)
Prints JSON; every listed item is a problem. Exit: 0 clean, 1 problems found.
Long sentences are listed when they are more than 10% of the text, or when one has more than 40 words.
"""
import argparse
import json
import re
import sys
import textwrap
from pathlib import Path

import docvocab

MAX_RATIO = 0.10
MAX_WORDS = 40
LIMIT_TEXT, LIMIT_STEP = 25, 20

# --- Sensitive data ---------------------------------------------------------
AT = re.compile(r"(?<![\w.+/-])([\w.+-]+)@([A-Za-z0-9][\w-]*(?:\.[\w-]+)*)")
AT_ALLOWED_HOST = re.compile(r"(?:.*\.)?example\.(?:com|org|net)|v?\d+(?:\.\d+){0,2}|latest|next|main|master|.*\.(?:service|socket|timer)", re.I)
AT_ALLOWED = {"git@github.com", "git@gitlab.com", "git@bitbucket.org", "user@host", "user@server"}
SECRETS = [
    ("private key", re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY")),
    ("access token", re.compile(r"\b(?:gh[pousr]_[A-Za-z0-9]{20,}|github_pat_\w{20,}|glpat-[\w-]{15,}|xox[abprs]-[\w-]{10,}"
                                r"|AKIA[0-9A-Z]{16}|sk-[\w-]{20,}|[sr]k_(?:live|test)_\w{16,}|whsec_\w{16,}|AIza[\w-]{30,}"
                                r"|npm_[A-Za-z0-9]{30,}|pypi-[\w-]{30,}|hf_[A-Za-z0-9]{30,}|SG\.[\w-]{16,}\.[\w-]{16,}"
                                r"|eyJ[\w-]{10,}\.eyJ[\w-]{10,}\.[\w-]+)")),
    ("access token", re.compile(r"\b(?i:bearer|basic)\s+(?=\S*\d|\S*[a-z][A-Z])[\w+/=.~-]{12,}")),
    ("literal secret", re.compile(r"(?i)\b\w*(?:password|passwd|senha|secret|token|api_?key)\w*[\"']?\s*[:=]\s*[\"'][^\"'<$\{\}\s]{4,}[\"']")),
    ("literal secret", re.compile(r"\b(?:mysql\w*|mariadb[\w-]*)\s(?:.*\s)?-p(?![$<{\"'])\S{4,}|\bsshpass\s+-p\s*(?![$<{\"'])\S{4,}")),
]
URL_LOGIN = re.compile(r"(\b[a-z][a-z0-9+.-]*://)([^\s/:@\"']*):([^\s/\"']+)@", re.I)
# KEY=value and "key: value" without quotes. An upper-case key, as in .env or Compose, takes any literal value.
BARE_SECRET = re.compile(r"(?<!\w)(\w*(?:password|passwd|pwd|passphrase|senha|secret|token|(?:api|access|private|secret)_?key))"
                         r"(\s*[:=]\s*)([^\s\"'`$<>{}()\[\],;\\]{4,})(?=[\s\"'`&;}]|$)(.*)", re.I)
PLACEHOLDER = re.compile(r"true|false|none|null|yes|no|required|optional|string|text|change[-_]?me|example|placeholder|redacted"
                         r"|removido|your\w*|x+|\*+|\.+|password|passwd|pass|secret|token|\d{1,6}|[~./].*", re.I)


def bare_secret(line):
    for m in BARE_SECRET.finditer(line):
        key, separator, value, rest = m.groups()
        if PLACEHOLDER.fullmatch(value) or re.fullmatch(r"[A-Za-z_]\w*(?:\.[A-Za-z_]\w*)+", value) or "://" in value:
            continue
        if key == key.upper():
            if "=" in separator or not re.match(r"\s*[^\s#`\"'}&\\]", rest):   # "TOKEN: read from ..." is a sentence
                return True
        elif len(value) >= 8 and re.search(r"\d", value):
            return True
    return False


HOME = re.compile(r"(?:/home/|/Users/|[A-Z]:\\+Users\\+)([A-Za-z_][\w.-]*)")
HOME_ALLOWED = {"user", "username", "usuario", "you", "app", "node", "ubuntu", "runner", "vscode", "shared", "public"}
PRIVATE_IP = re.compile(r"(?<![\d.])(?:10(?:\.\d{1,3}){3}|172\.(?:1[6-9]|2\d|3[01])(?:\.\d{1,3}){2}|192\.168(?:\.\d{1,3}){2})(?![\d]|\.\d)")
INTERNAL_HOST = re.compile(r"\b[a-z0-9][\w-]*(?:\.[\w-]+)*\.(?:local|lan|internal|intranet|corp|home\.arpa)\b", re.I)


def sensitive(text, profile):
    found = []
    for n, line in enumerate(text.splitlines(), 1):
        for m in URL_LOGIN.finditer(line):
            if not re.match(r"[$<{]", m[3]) and not PLACEHOLDER.fullmatch(m[3]):
                found.append((n, "password in a URL (value not shown)"))
        line = URL_LOGIN.sub(r"\1", line)   # what is left has no password that a message could repeat
        for m in AT.finditer(line):
            if m[0].lower() not in AT_ALLOWED and not AT_ALLOWED_HOST.fullmatch(m[2]):
                found.append((n, f"e-mail or user name: {m[0]}"))
        for name, pattern in SECRETS:
            if pattern.search(line):
                found.append((n, f"{name} (value not shown)"))
        if bare_secret(line):
            found.append((n, "literal secret (value not shown)"))
        for m in HOME.finditer(line):
            if m[1].lower() not in HOME_ALLOWED:
                found.append((n, f"user name in a path: {m[0]}"))
        if profile == "overview":
            for m in [*PRIVATE_IP.finditer(line), *INTERNAL_HOST.finditer(line)]:
                found.append((n, f"internal address in an overview, use the role of the machine: {m[0]}"))
    return found


# --- References and excerpts ------------------------------------------------
class Section:
    def __init__(self, repo, path):
        self.repo, self.path = Path(repo).resolve(), Path(path).resolve()
        self.doc = self.path.parent.parent
        self.name = self.path.name
        self.text = self.path.read_text(encoding="utf-8")
        self.doc_dir = self.doc.relative_to(self.repo).as_posix()
        self.section_dir = f"{self.doc_dir}/{self.path.parent.name}"

    def project_lines(self, path):
        """Lines of a project file, or an error message."""
        target = (self.repo / path).resolve()
        if not target.is_relative_to(self.repo) or not target.exists():
            return None, f"{path} does not exist in the project"
        if target.is_dir():
            return [], None
        return target.read_text(encoding="utf-8", errors="replace").splitlines(), None

    def check_span(self, path, first, last):
        lines, error = self.project_lines(path)
        if error or first is None:
            return lines, error
        if last < first or first < 1 or last > len(lines):
            return lines, f"{path}:{first}-{last} is out of range, the file has {len(lines)} lines"
        return lines, None

    def references(self):
        found = []
        for ref in docvocab.refs(self.text, self.name, self.section_dir, self.doc_dir):
            _, error = self.check_span(ref.path, ref.first, ref.last)
            if error:
                found.append((ref.line, error))
            m = re.fullmatch(r"`?([^`]+?):(\d+(?:-\d+)?)`?", ref.label)
            if m and (m[1], *docvocab.span(m[2])) != (ref.path, ref.first, ref.last):
                found.append((ref.line, f"link text '{ref.label}' and its target do not match"))
        for fig in docvocab.figures(self.text, self.name):
            names = [f"diagrams/{fig.name}.dot", f"diagrams/{fig.name}.drawio"] if fig.kind == "diagram" else [f"images/{fig.name}"]
            if not any((self.doc / n).is_file() for n in names):
                found.append((fig.line, f"{' or '.join(names)} does not exist"))
        for line, target in docvocab.internal_links(self.text, self.name, self.section_dir, self.doc_dir):
            if not (self.doc / target).exists():
                found.append((line, f"{target} does not exist in the document"))
        return sorted(found)

    def excerpts(self):
        found = []
        for block in docvocab.code_blocks(self.text, self.name, self.section_dir):
            if block.path is None:
                continue
            lines, error = self.check_span(block.path, block.first, block.last)
            if not error and block.first is None:
                error = f"excerpt of {block.path} needs a line range"
            if error:
                found.append((block.line, error))
                continue
            want = dedent(lines[block.first - 1:block.last])
            got = dedent(block.body)
            if len(want) != len(got):
                found.append((block.line, f"{block.path}:{block.first}-{block.last} has {len(want)} lines, the excerpt has {len(got)}"))
                continue
            for n, (a, b) in enumerate(zip(want, got)):
                if not same_line(a, b):
                    found.append((block.line + n + 1, f"differs from {block.path}:{block.first + n}, which reads: {a.strip()}"))
        return found

    def texts(self):
        """This section and the sources of its diagrams."""
        yield "", self.text
        for fig in docvocab.figures(self.text, self.name):
            for ext in (".dot", ".drawio"):
                path = self.doc / "diagrams" / (fig.name + ext)
                if fig.kind == "diagram" and path.is_file():
                    yield f"diagrams/{path.name}: ", path.read_text(encoding="utf-8")


def dedent(lines):
    return [line.rstrip() for line in textwrap.dedent("\n".join(lines)).split("\n")]


def same_line(source, excerpt):
    """Equal, or equal except where the excerpt shows a one-word marker such as <redacted>."""
    if source == excerpt:
        return True
    parts = re.split(r"<[^\W\d_]+>", excerpt)
    return len(parts) > 1 and re.fullmatch(".+?".join(map(re.escape, parts)), source) is not None


# --- Sentence length --------------------------------------------------------
ABBREVIATION = re.compile(r"\b(e\.g|i\.e|etc|vs|cf|approx|no|fig|p\. ?ex|ex|pág|núm|art)\.(?=\s)", re.I)
SENTENCE_END = re.compile(r"(?<=[.!?:])[)\"'”’]*\s+")


def boundary_mark(match):
    """End of a paragraph, with the line breaks of the text that it replaces."""
    return " ¶ " + "\n" * match[0].count("\n")


def latex_paragraphs(text):
    """Yield (line, limit, paragraph) of running text."""
    text = re.sub(r"(?<!\\)%.*", "", text)
    for env in ("longtable", "tabular", "tabularx", "sequence", "tikzpicture", "figure", "table", "equation", "align"):
        text = docvocab.blank(text, re.compile(rf"\\begin\{{{env}\*?\}}.*?\\end\{{{env}\*?\}}", re.S))
    text = re.sub(r"\\src\{[^{}]*\}\{[^{}]*\}", "REF", text)
    text = re.sub(r"\\(?:texttt|url|nolinkurl|path)\{[^{}]*\}", "CODE", text)
    text = re.sub(r"\\begin\{concept\}\{[^{}]*\}", r"\\begin{concept}", text)
    nested = r"\{(?:[^{}]|\{[^{}]*\})*\}"
    text = re.sub(rf"\\(?:diagram|image){nested}{nested}", boundary_mark, text)
    text = re.sub(rf"\\(?:(?:sub)*section|paragraph|caption|label|ref|input)\*?{nested}", boundary_mark, text)
    steps, paragraph, start = 0, [], 1

    def flush():
        joined = " ".join(paragraph).strip()
        paragraph.clear()
        return joined

    for n, line in enumerate(text.splitlines() + [""], 1):
        for piece in re.split(r"(\\begin\{\w+\*?\}(?:\[[^\]]*\])?|\\end\{\w+\*?\}|\\item\b(?:\[[^\]]*\])?|¶)", line) if line.strip() else [None]:
            boundary = piece is None or re.match(r"\\begin|\\end|\\item|¶", piece)
            if boundary:
                limit = LIMIT_STEP if steps else LIMIT_TEXT
                if paragraph:
                    yield start, limit, flush()
                if piece and "{steps}" in piece:
                    steps += 1 if piece.startswith("\\begin") else -1
            elif piece.strip():
                if not paragraph:
                    start = n
                paragraph.append(piece.strip())


def markdown_paragraphs(text):
    text = re.sub(r"<!--.*?-->", lambda m: "\n" * m[0].count("\n"), text, flags=re.S)
    paragraph, start, limit = [], 1, LIMIT_TEXT
    for n, line in enumerate(text.splitlines() + [""], 1):
        line = re.sub(r"^\s*(?:>\s?)+", "", line)
        item = re.match(r"\s*(?:([-*+])|\d+[.)])\s+", line)
        skip = not line.strip() or re.match(r"\s*(?:#{1,6}\s|\||\[!\w+\]|!\[)", line)
        if (skip or item) and paragraph:
            yield start, limit, " ".join(paragraph)
            paragraph = []
        if skip:
            if not line.strip():
                limit = LIMIT_TEXT
            continue
        if item:
            limit = LIMIT_TEXT if item[1] else LIMIT_STEP
            line = line[item.end():]
        if not paragraph:
            start = n
        line = re.sub(r"!\[[^\]]*\]\([^)]*\)", "", line)
        line = re.sub(r"`[^`]*`", "CODE", line)
        line = re.sub(r"\[([^\]]*)\]\((?:<[^>]*>|[^)]*)\)", lambda m: "REF" if re.search(r"[/:.]", m[1]) else m[1], line)
        paragraph.append(line.strip())


def sentences(paragraph):
    paragraph = ABBREVIATION.sub(lambda m: m[0].replace(".", "\0"), paragraph)
    paragraph = re.sub(r"\\[A-Za-z]+\*?|[{}*]", " ", paragraph)
    for sentence in SENTENCE_END.split(paragraph):
        count = sum(1 for w in sentence.split() if re.search(r"\w", w))
        if count:
            yield count, " ".join(sentence.replace("\0", ".").split())


def style(text, name):
    body = docvocab.prose(text, name)
    total, over = 0, []
    for line, limit, paragraph in (markdown_paragraphs if docvocab.is_markdown(name) else latex_paragraphs)(body):
        for count, sentence in sentences(paragraph):
            total += 1
            if count > limit:
                over.append({"line": line, "words": count, "limit": limit, "text": sentence})
    ratio = len(over) / total if total else 0.0
    listed = [s for s in over if ratio > MAX_RATIO or s["words"] > MAX_WORDS]
    return {"sentences": total, "over_limit": len(over), "ratio": round(ratio, 3),
            "longest": sorted(listed, key=lambda s: -s["words"])[:10]}


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--repo", required=True)
    ap.add_argument("--profile", required=True, choices=["technical", "overview"])
    ap.add_argument("section")
    args = ap.parse_args()
    section = Section(args.repo, args.section)

    def items(pairs):
        return [{"line": n, "message": m} for n, m in pairs]

    result = {"refs": items(section.references()), "excerpts": items(section.excerpts()),
              "sensitive": items((n, where + m) for where, text in section.texts() for n, m in sensitive(text, args.profile)),
              "style": style(section.text, section.name)}
    print(json.dumps(result, indent=1, ensure_ascii=False))
    return 1 if result["refs"] or result["excerpts"] or result["sensitive"] or result["style"]["longest"] else 0


if __name__ == "__main__":
    sys.exit(main())

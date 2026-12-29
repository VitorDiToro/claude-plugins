"""Read the document vocabulary (see references/writing-style.md) from LaTeX and Markdown sections."""
import posixpath
import re
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import unquote


@dataclass
class Ref:
    """A reference to project lines. first and last are None when it names a whole file or folder."""
    line: int
    path: str
    first: int | None
    last: int | None
    label: str = ""      # Markdown link text


@dataclass
class Block:
    """A code block. path is None for commands that do not come from a project file."""
    line: int
    path: str | None
    first: int | None
    last: int | None
    body: list


@dataclass
class Figure:
    line: int
    kind: str       # "diagram" or "image"
    name: str       # diagram name without extension, or image file name


TEX_BLOCK = re.compile(r"\\begin\{codeblock\}\{([^{}]*)\}\{([^{}]*)\}\{([^{}]*)\}[ \t]*\n(.*?)\n?[ \t]*\\end\{codeblock\}", re.S)
TEX_SHELL = re.compile(r"\\begin\{shell\}[ \t]*\n(.*?)\n?[ \t]*\\end\{shell\}", re.S)
TEX_SRC = re.compile(r"\\src\{([^{}]*)\}\{([^{}]*)\}")
TEX_FIGURE = re.compile(r"\\(diagram|image)\{([^{}]*)\}")
MD_LINK = re.compile(r"(?<!!)\[([^\]]*)\]\((<[^>]*>|[^)\s]*)\)")
MD_BLOCK = re.compile(r"(?:^\w[\w ]*: *\[[^\]]*\]\((<[^>\n]*>|[^)\s]*)\)[ \t]*\n\s*?)?^(`{3,}|~{3,})([^\n`]*)\n(.*?)\n?^\2[ \t]*$", re.S | re.M)
MD_FIGURE = re.compile(r"!\[[^\]]*\]\((?:\.\./)?(diagrams|images)/(<[^>]*>|[^)\s]*)\)")


def is_markdown(section):
    return Path(section).suffix == ".md"


def line_of(text, index):
    return text.count("\n", 0, index) + 1


def span(lines):
    """'12-20' -> (12, 20), '12' -> (12, 12), '' -> (None, None)."""
    m = re.fullmatch(r"\s*(\d+)(?:\s*[-–]+\s*(\d+))?\s*", lines)
    return (int(m[1]), int(m[2] or m[1])) if m else (None, None)


def md_target(target, section_dir):
    """Resolve a relative link to (repository path, first, last), or None for links that stay in the document."""
    target = unquote(target.strip("<>"))
    if re.match(r"[a-z][a-z0-9+.-]*:|#|/", target, re.I):
        return None
    path, _, anchor = target.partition("#")
    m = re.fullmatch(r"L(\d+)(?:-L?(\d+))?", anchor)
    first, last = (int(m[1]), int(m[2] or m[1])) if m else (None, None)
    return posixpath.normpath(posixpath.join(section_dir, path)), first, last


def blank(text, pattern):
    """Replace matches with blank lines, so line numbers stay the same."""
    return pattern.sub(lambda m: "\n" * m[0].count("\n"), text)


def code_blocks(text, section, section_dir=""):
    blocks = []
    if not is_markdown(section):
        for m in TEX_BLOCK.finditer(text):
            blocks.append(Block(line_of(text, m.start()), m[2], *span(m[3]), m[4].split("\n")))
        for m in TEX_SHELL.finditer(text):
            blocks.append(Block(line_of(text, m.start()), None, None, None, m[1].split("\n")))
    else:
        for m in MD_BLOCK.finditer(text):
            target = md_target(m[1], section_dir) if m[1] else None
            path, first, last = target or (None, None, None)
            blocks.append(Block(line_of(text, m.start()), path, first, last, m[4].split("\n")))
    return sorted(blocks, key=lambda b: b.line)


def prose(text, section):
    """The text without code blocks. Line numbers are preserved."""
    if is_markdown(section):
        return MD_BLOCK.sub(lambda m: "\n" * m[0].count("\n"), text)
    return blank(blank(text, TEX_BLOCK), TEX_SHELL)


def refs(text, section, section_dir="", document_dir=None):
    """References in the prose. document_dir: links that resolve inside it are not project references."""
    body, found = prose(text, section), []
    if not is_markdown(section):
        return [Ref(line_of(body, m.start()), m[1], *span(m[2])) for m in TEX_SRC.finditer(body)]
    for m in MD_LINK.finditer(body):
        target = md_target(m[2], section_dir)
        if target and not (document_dir and (target[0] + "/").startswith(document_dir + "/")):
            found.append(Ref(line_of(body, m.start()), *target, m[1]))
    return found


def figures(text, section):
    body = prose(text, section)
    if not is_markdown(section):
        return [Figure(line_of(body, m.start()), m[1], m[2]) for m in TEX_FIGURE.finditer(body)]
    result = []
    for m in MD_FIGURE.finditer(body):
        name = unquote(m[2].strip("<>"))
        kind = m[1][:-1]
        result.append(Figure(line_of(body, m.start()), kind, Path(name).stem if kind == "diagram" else name))
    return result


def internal_links(text, section, section_dir, document_dir):
    """Markdown links to other files of the document, as (line, path relative to the document)."""
    if not is_markdown(section):
        return []
    body, found = prose(text, section), []
    for m in MD_LINK.finditer(body):
        target = md_target(m[2], section_dir)
        if target and target[0].startswith(document_dir + "/"):
            found.append((line_of(body, m.start()), target[0][len(document_dir) + 1:]))
    return found

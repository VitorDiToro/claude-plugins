#!/usr/bin/env python3
"""Create and track one generated document. The manifest records, per section, what it was made from.

Usage: python3 docproject.py COMMAND --repo REPO --out DOC_DIR [options]

  init    --profile technical|overview [--format latex|markdown] --language CODE --title T --subtitle S [--replace]
          fails while another document of the project is unfinished, unless --ignore-unfinished
  record  --section ID [--sources PATH...] [--rewritten FILE...] [--kept FILE...] [--screenshots FILE...] [--unverified]
          [--compared]           the text was compared with the sources that changed; without it they stay "changed"
  status  [--language CODE]      prints JSON, changes nothing
  backup  [FILE...]              copies to previous/<date>/ (no FILE: the whole document)
  drop    --section ID           backs up and removes a section
  finish  [--allow-unverified] [--accept-unassigned]
          records the project files, the date and the commit; fails while a section is older than the code

PATH is relative to REPO, FILE is relative to DOC_DIR. Project files that a section cites are sources without --sources;
without this option, record keeps the sources of the last record. Exit: 0 ok, 1 error (message on stderr).
"""
import argparse
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
from datetime import date
from fnmatch import fnmatch
from pathlib import Path

import docvocab

PLUGIN_VERSION = "1.0.0"
SKILL = Path(__file__).resolve().parent.parent
SKIPPED_DIRS = {".git", ".hg", ".svn", "node_modules", ".venv", "venv", "__pycache__", "dist", "build", "target",
                ".tox", ".mypy_cache", ".pytest_cache", ".idea", ".vscode"}
SECRET_NAMES = [".env", ".env.*", "*.pem", "*.key", "*.p12", "*.pfx", "*.jks", "id_rsa*", "id_dsa*", "id_ecdsa*",
                "id_ed25519*", ".netrc", ".npmrc", ".pgpass", "credentials.json"]
PUBLIC_NAMES = ["*.example", "*.sample", "*.template", "*.dist"]
BABEL = {"en": "english", "en-us": "english", "en-gb": "british", "pt": "brazilian", "pt-br": "brazilian",
         "pt-pt": "portuguese", "es": "spanish", "fr": "french", "de": "ngerman", "it": "italian", "nl": "dutch",
         "pl": "polish", "cs": "czech", "sv": "swedish", "da": "danish", "fi": "finnish", "ro": "romanian",
         "tr": "turkish", "ru": "russian", "uk": "ukrainian", "ca": "catalan", "gl": "galician"}
GITIGNORE = """\
# Written by project-documenter: only the sources of the documents go to git.
*
!*/
!.gitignore
!*.tex
!*.sty
!*.md
!*.svg
!*.drawio
!*.dot
!*.png
!*.jpg
!*.jpeg
!build.sh
!manifest.json
previous/
.build/
"""
TEX_ESCAPES = {"\\": r"\textbackslash{}", "{": r"\{", "}": r"\}", "$": r"\$", "&": r"\&", "#": r"\#", "%": r"\%",
               "_": r"\_", "^": r"\textasciicircum{}", "~": r"\textasciitilde{}"}


class Failure(Exception):
    pass


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest() if path.is_file() else None


def to_json(data):
    """JSON that is always valid UTF-8, also with file names that are not (they have lone surrogates)."""
    text = json.dumps(data, indent=1, ensure_ascii=False)
    return re.sub("[\ud800-\udfff]", lambda m: f"\\u{ord(m[0]):04x}", text) + "\n"


def write_atomic(path, text):
    """An error or an interruption leaves the old file, never half of the new one."""
    new = path.with_name(path.name + ".tmp")
    new.write_text(text, encoding="utf-8")
    os.replace(new, path)


def read_manifest(path):
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(data, dict) and isinstance(data.get("sections"), dict):
            return data
    except ValueError:
        pass
    raise Failure(f"{path} is damaged: restore it (from git, for example), or start over with init --replace")


def is_secret(name):
    return any(fnmatch(name, p) for p in SECRET_NAMES) and not any(fnmatch(name, p) for p in PUBLIC_NAMES)


class Document:
    def __init__(self, repo, out):
        self.repo, self.out = Path(repo).resolve(), Path(out).resolve()
        self.manifest_path = self.out / "manifest.json"
        self.data = None

    # --- Loading and saving -------------------------------------------------
    def load(self):
        if not self.manifest_path.exists():
            raise Failure(f"no document in {self.out}: run init first")
        self.data = read_manifest(self.manifest_path)
        if not self.main.is_file():
            raise Failure(f"{self.main.name} does not exist: restore it (from git, for example), or start over with init --replace")
        return self

    def save(self):
        self.data["sections"] = dict(sorted(self.data["sections"].items()))
        write_atomic(self.manifest_path, to_json(self.data))

    @property
    def suffix(self):
        return ".md" if self.data["format"] == "markdown" else ".tex"

    @property
    def main(self):
        return self.out / (self.data["profile"] + self.suffix)

    def section_file(self, section):
        return f"sections/{section}{self.suffix}"

    # --- Project files ------------------------------------------------------
    def git(self, *args):
        try:
            r = subprocess.run(["git", "-C", str(self.repo), *args], capture_output=True)
        except OSError:   # git is not installed
            return None
        return r.stdout.decode("utf-8", "surrogateescape") if r.returncode == 0 else None

    def git_files(self):
        """Empty without git, and in a folder that an outer repository ignores."""
        listing = self.git("ls-files", "-z", "--cached", "--others", "--exclude-standard") or ""
        return [n for n in listing.split("\0") if n]

    def project_files(self):
        names = self.git_files()
        if not names:
            for folder, dirs, files in os.walk(self.repo):
                dirs[:] = [d for d in dirs if d not in SKIPPED_DIRS]
                names += [(Path(folder) / f).relative_to(self.repo).as_posix() for f in files]
        root = self.out.parent if self.out.parent != self.repo else self.out
        own = root.relative_to(self.repo).as_posix() + "/" if root.is_relative_to(self.repo) else None
        result = {}
        for name in sorted(set(names)):
            path = self.repo / name
            if (own and name.startswith(own)) or is_secret(path.name) or path.is_symlink() or not path.is_file():
                continue
            result[name] = digest(path)
        return result

    # --- Sections -----------------------------------------------------------
    def read_section(self, section):
        """Output files and cited project files of a section, read from its text."""
        rel = self.section_file(section)
        path = self.out / rel
        if not path.is_file():
            raise Failure(f"{rel} does not exist")
        text = path.read_text(encoding="utf-8")
        inside = self.out.is_relative_to(self.repo)
        doc_dir = self.out.relative_to(self.repo).as_posix() if inside else None
        section_dir = f"{doc_dir}/sections" if inside else ""
        outputs = [rel]
        for fig in docvocab.figures(text, rel):
            names = [f"diagrams/{fig.name}.dot", f"diagrams/{fig.name}.drawio"] if fig.kind == "diagram" else [f"images/{fig.name}"]
            outputs += [n for n in names if (self.out / n).is_file() and n not in outputs]
        cited = [r.path for r in docvocab.refs(text, rel, section_dir, doc_dir)]
        cited += [b.path for b in docvocab.code_blocks(text, rel, section_dir) if b.path]
        return outputs, [c for c in dict.fromkeys(cited) if (self.repo / c).is_file()]

    def section_title(self, section):
        path = self.out / self.section_file(section)
        if not path.is_file():
            return section
        text = path.read_text(encoding="utf-8")
        m = re.search(r"^# +(.+?)\s*$", docvocab.prose(text, "x.md"), re.M)
        return m[1] if m else section

    def update_main(self):
        """Rewrite the generated parts of the main file: section list, date and commit."""
        text = self.main.read_text(encoding="utf-8")
        ids = sorted(self.data["sections"])
        when, commit = self.data["generated"], self.data["commit"]
        if self.suffix == ".tex":
            inputs = "".join(f"\\input{{sections/{i}.tex}}\n" for i in ids)
            text = replace_between(text, "% sections:begin", "% sections:end", inputs)
            text = re.sub(r"(?m)^\\newcommand\{\\docdate\}\{.*\}$", lambda _: rf"\newcommand{{\docdate}}{{{when}}}", text)
            text = re.sub(r"(?m)^\\newcommand\{\\doccommit\}\{.*\}$", lambda _: rf"\newcommand{{\doccommit}}{{{commit}}}", text)
        else:
            links = "".join(f"{n}. [{self.section_title(i)}](sections/{i}.md)\n" for n, i in enumerate(ids, 1))
            text = replace_between(text, "<!-- sections:begin", "<!-- sections:end", links)
            meta = when + (f" · `{commit}`" if commit else "") + "\n" if when else ""
            text = replace_between(text, "<!-- meta:begin", "<!-- meta:end", meta)
        write_atomic(self.main, text)

    def unrecorded(self):
        found = {p.stem for p in (self.out / "sections").glob("*" + self.suffix)}
        return sorted(found - set(self.data["sections"]))

    def edited(self, section):
        """Files of a recorded section that no longer match their hash, or that no record knows."""
        record = self.data["sections"].get(section)
        if not record:
            return []
        edited = [f for f, o in record["outputs"].items() if digest(self.out / f) not in (None, o["sha256"])]
        if (self.out / self.section_file(section)).is_file():
            known = {f for r in self.data["sections"].values() for f in r["outputs"]}
            edited += [f for f in self.read_section(section)[0] if f not in known]
        return edited

    def changed_sources(self, section):
        return [s for s, h in self.data["sections"][section]["sources"].items() if digest(self.repo / s) != h]

    def unassigned(self):
        """Project files that changed since the last finish and that no section has as a source."""
        if not self.data["complete"]:
            return {"new": [], "changed": [], "removed": []}
        now, before = self.project_files(), self.data["project_files"]
        used = {s for r in self.data["sections"].values() for s in r["sources"]}
        return {"new": [f for f in now if f not in before and f not in used],
                "changed": [f for f in now if f in before and now[f] != before[f] and f not in used],
                "removed": [f for f in before if f not in now and f not in used]}


def replace_between(text, begin, end, body):
    """Replace the lines between the line that starts with begin and the one that starts with end."""
    lines = text.splitlines(keepends=True)
    try:
        first = next(i for i, line in enumerate(lines) if line.startswith(begin))
        last = next(i for i, line in enumerate(lines) if i > first and line.startswith(end))
    except StopIteration:
        raise Failure(f"the main file lost its '{begin}' and '{end}' lines") from None
    return "".join(lines[:first + 1]) + body + "".join(lines[last:])


# --- Commands ---------------------------------------------------------------
def unfinished_neighbors(doc):
    """Other documents of the project whose generation did not reach finish."""
    found = []
    for path in sorted(doc.out.parent.glob("*/manifest.json")):
        if path != doc.manifest_path and not read_manifest(path).get("complete"):
            found.append(path.parent.relative_to(doc.repo).as_posix() if path.is_relative_to(doc.repo) else str(path.parent))
    return found


def cmd_init(doc, args):
    if not args.ignore_unfinished and (open_docs := unfinished_neighbors(doc)):
        raise Failure(f"{', '.join(open_docs)} is not finished: complete it (all sections verified, finish, build) before "
                      "you start another document. Pass --ignore-unfinished only for a document that the user abandoned")
    if doc.manifest_path.exists():
        if not args.replace:
            raise Failure(f"{doc.out} already has a document: use status to update it, or --replace to start over")
        try:
            doc.load()
        except Failure:   # a damaged document can also be replaced
            doc.data = {"profile": args.profile, "format": args.format}
        if old := everything(doc):
            copy_to_previous(doc, old)
        for name in ("sections", "diagrams", "images"):
            shutil.rmtree(doc.out / name, ignore_errors=True)
        doc.main.unlink(missing_ok=True)
        doc.manifest_path.unlink()
    for name in ("sections", "diagrams", "images"):
        (doc.out / name).mkdir(parents=True, exist_ok=True)
    doc.data = {"schema": 1, "plugin_version": PLUGIN_VERSION, "profile": args.profile, "format": args.format,
                "language": args.language, "commit": "", "generated": "", "complete": False,
                "project_files": {}, "sections": {}}
    if args.format == "latex":
        babel = BABEL.get(args.language.lower()) or BABEL.get(args.language.lower().split("-")[0])
        if not babel:
            print(f"warning: no hyphenation known for language '{args.language}', using English rules", file=sys.stderr)
        text = (SKILL / "assets/template.tex").read_text(encoding="utf-8").replace("@@BABEL@@", babel or "english")
        title, subtitle = ("".join(TEX_ESCAPES.get(c, c) for c in s) for s in (args.title, args.subtitle))
        shutil.copy(SKILL / "assets/projectdoc.sty", doc.out)
    else:
        text = (SKILL / "assets/template.md").read_text(encoding="utf-8")
        title, subtitle = args.title, args.subtitle
    doc.main.write_text(text.replace("@@TITLE@@", title).replace("@@SUBTITLE@@", subtitle), encoding="utf-8")
    shutil.copy(SKILL / "scripts/build.sh", doc.out)
    ignore = doc.out.parent / ".gitignore"
    if not ignore.exists():
        ignore.write_text(GITIGNORE, encoding="utf-8")
    doc.save()
    print(doc.out)


def cmd_record(doc, args):
    doc.load()
    old = doc.data["sections"].get(args.section, {"outputs": {}, "screenshots": [], "sources": {}})
    outputs, cited = doc.read_section(args.section)
    rewritten, kept = {*args.rewritten, *args.screenshots}, set(args.kept)
    unknown = (rewritten | kept) - set(outputs)
    if unknown:
        raise Failure(f"not part of section {args.section}: {', '.join(sorted(unknown))}")
    unexplained = [f for f in doc.edited(args.section) if f in outputs and f not in rewritten | kept]
    if unexplained:
        raise Failure(f"new or changed since the last record: {', '.join(unexplained)}. Pass each one to --rewritten "
                      "(you made or changed it) or --kept (the user made or changed it)")
    missing = [s for s in args.sources if not (doc.repo / s).is_file()]
    if missing:
        raise Failure(f"no such project file: {', '.join(missing)}")
    named = args.sources or [s for s in old["sources"] if not args.compared or (doc.repo / s).is_file()]
    sources = {s: digest(doc.repo / s) for s in sorted({*cited, *named}) if not is_secret(Path(s).name)}
    behind = [] if args.compared else [s for s in sources if s in old["sources"] and sources[s] != old["sources"][s]]
    sources.update({s: old["sources"][s] for s in behind})
    doc.data["sections"][args.section] = {
        "outputs": {f: {"sha256": digest(doc.out / f),
                        "user_edited": f in kept or (f not in rewritten and old["outputs"].get(f, {}).get("user_edited", False))}
                    for f in outputs},
        "screenshots": sorted({*args.screenshots, *(s for s in old["screenshots"] if s in outputs)}),
        "sources": sources,
        "verified": not args.unverified,
    }
    doc.save()
    doc.update_main()
    print(f"{args.section}: {len(outputs)} files, {len(sources)} sources")
    if behind:
        print(f"still marked as changed: {', '.join(behind)}. Compare the section with them, then record with --compared")


def section_status(doc, section, record):
    changed, edited = doc.changed_sources(section), doc.edited(section)
    missing = [f for f in record["outputs"] if not (doc.out / f).is_file()]
    by_user = {f for f, o in record["outputs"].items() if o["user_edited"]} | set(edited)
    text_by_user = doc.section_file(section) in by_user
    if changed or missing:
        action = "backup_then_update" if text_by_user else "update"
    elif edited or (text_by_user and not record["verified"]):
        action = "verify"
    elif not record["verified"]:
        action = "recheck"   # an earlier run stopped before the report of the verifier
    else:
        action = "skip"
    return {"action": action, "changed_sources": changed, "edited_outputs": edited, "missing_outputs": missing,
            "backup": sorted(by_user - set(missing)) if changed or missing else [],
            "keep_diagrams": sorted(f for f in by_user if f.startswith("diagrams/") and f not in missing),
            "stale_screenshots": record["screenshots"] if changed else [], "verified": record["verified"]}


def build_status(doc):
    """Compare the built files with their sources by date: ok, missing or stale."""
    diagrams = {p.with_suffix(""): p for ext in (".dot", ".drawio") for p in (doc.out / "diagrams").glob("*" + ext)}
    if doc.data["format"] == "markdown":
        pairs = [(stem.with_suffix(".svg"), [src]) for stem, src in diagrams.items()]
    else:
        inputs = [doc.main, *doc.out.glob("*.sty"), *(doc.out / "sections").glob("*.tex"), *diagrams.values(),
                  *(p for p in (doc.out / "images").glob("*") if p.is_file())]
        pairs = [(doc.main.with_suffix(".pdf"), inputs)]
    if any(not built.exists() for built, _ in pairs):
        return "missing"
    if any(src.stat().st_mtime > built.stat().st_mtime for built, sources in pairs for src in sources):
        return "stale"
    return "ok"


def cmd_status(doc, args):
    doc.load()
    data = doc.data
    sections = {i: section_status(doc, i, r) for i, r in data["sections"].items()}
    unassigned = doc.unassigned()
    result = {"up_to_date": False, "complete": data["complete"], "profile": data["profile"], "format": data["format"],
              "language": data["language"], "commit": data["commit"],
              "language_changed": bool(args.language) and args.language.lower() != data["language"].lower(),
              "build": build_status(doc), "sections": sections, "unrecorded_sections": doc.unrecorded(),
              "unassigned": unassigned}
    result["up_to_date"] = (data["complete"] and not result["language_changed"] and result["build"] == "ok"
                            and not result["unrecorded_sections"] and not any(unassigned.values())
                            and all(s["action"] == "skip" for s in sections.values()))
    print(to_json(result), end="")


def everything(doc):
    files = [doc.main, *(p for d in ("sections", "diagrams", "images") for p in (doc.out / d).rglob("*") if p.is_file())]
    generated = {".svg", ".pdf"}
    return [p.relative_to(doc.out).as_posix() for p in files
            if p.is_file() and not (p.parent.name == "diagrams" and p.suffix in generated)]


def copy_to_previous(doc, files):
    base, n = doc.out / "previous" / date.today().isoformat(), 1
    target = base
    while any((target / f).exists() for f in files):
        n += 1
        target = base.with_name(f"{base.name}-{n}")
    for f in files:
        if not (doc.out / f).is_file():
            raise Failure(f"no such file in the document: {f}")
        (target / f).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(doc.out / f, target / f)
    return target


def cmd_backup(doc, args):
    doc.load()
    paths = [(doc.out / f).resolve() for f in args.files]
    if outside := [str(p) for p in paths if not p.is_relative_to(doc.out)]:
        raise Failure(f"not in the document: {', '.join(outside)}")
    print(copy_to_previous(doc, [p.relative_to(doc.out).as_posix() for p in paths] or everything(doc)))


def cmd_drop(doc, args):
    doc.load()
    record = doc.data["sections"].get(args.section)
    if not record:
        raise Failure(f"section {args.section} is not recorded")
    shared = {f for i, r in doc.data["sections"].items() if i != args.section for f in r["outputs"]}
    mine = [f for f in record["outputs"] if f not in shared and (doc.out / f).is_file()]
    print(copy_to_previous(doc, mine))
    for f in mine:
        (doc.out / f).unlink()
        if f.startswith("diagrams/"):
            for ext in (".svg", ".pdf"):
                (doc.out / f).with_suffix(ext).unlink(missing_ok=True)
    del doc.data["sections"][args.section]
    doc.save()
    doc.update_main()


def cmd_finish(doc, args):
    doc.load()
    loose = doc.unrecorded()
    if loose:
        raise Failure(f"sections not recorded: {', '.join(loose)}")
    changed = [f for i in doc.data["sections"] for f in doc.edited(i)]
    if changed:
        raise Failure(f"new or changed since they were recorded: {', '.join(sorted(set(changed)))}. Record their sections first")
    behind = {i: s for i in doc.data["sections"] if (s := doc.changed_sources(i))}
    if behind:
        listed = "; ".join(f"{i} ({', '.join(s)})" for i, s in sorted(behind.items()))
        raise Failure(f"sections older than the code: {listed}. Compare each one with these files, correct it, "
                      "and record it with --compared")
    unassigned = doc.unassigned()
    if any(unassigned.values()) and not args.accept_unassigned:
        listed = "; ".join(f"{kind}: {', '.join(files)}" for kind, files in unassigned.items() if files)
        raise Failure(f"project files that no section covers ({listed}). Read them and write about the ones that matter to the "
                      "reader. Then pass --accept-unassigned for the others")
    unverified = [i for i, r in doc.data["sections"].items() if not r["verified"]]
    if unverified and not args.allow_unverified:
        raise Failure(f"sections not verified: {', '.join(sorted(unverified))}. Wait for their verifiers, then record them. "
                      "Pass --allow-unverified only when the verifier failed twice")
    commit = (doc.git("rev-parse", "--short", "HEAD") or "").strip() if doc.git_files() else ""
    if commit:
        root = doc.out.parent if doc.out.parent != doc.repo else doc.out
        exclude = [f":(exclude){root.relative_to(doc.repo).as_posix()}"] if root.is_relative_to(doc.repo) else []
        if (doc.git("status", "--porcelain", "--", ".", *exclude) or "").strip():
            commit += "-dirty"
    doc.data.update(commit=commit, generated=date.today().isoformat(), complete=True, project_files=doc.project_files())
    doc.save()
    doc.update_main()
    print(f"{len(doc.data['sections'])} sections, commit {commit or 'none'}")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="command", required=True)

    def command(name, func):
        p = sub.add_parser(name)
        p.add_argument("--repo", required=True)
        p.add_argument("--out", required=True)
        p.set_defaults(func=func)
        return p

    p = command("init", cmd_init)
    p.add_argument("--profile", required=True, choices=["technical", "overview"])
    p.add_argument("--format", default="latex", choices=["latex", "markdown"])
    p.add_argument("--language", required=True)
    p.add_argument("--title", required=True)
    p.add_argument("--subtitle", required=True)
    p.add_argument("--replace", action="store_true")
    p.add_argument("--ignore-unfinished", action="store_true")
    p = command("record", cmd_record)
    p.add_argument("--section", required=True)
    for option in ("--sources", "--rewritten", "--kept", "--screenshots"):
        p.add_argument(option, nargs="+", action="extend", default=[])
    p.add_argument("--unverified", action="store_true")
    p.add_argument("--compared", action="store_true")
    command("status", cmd_status).add_argument("--language")
    command("backup", cmd_backup).add_argument("files", nargs="*")
    command("drop", cmd_drop).add_argument("--section", required=True)
    p = command("finish", cmd_finish)
    p.add_argument("--allow-unverified", action="store_true")
    p.add_argument("--accept-unassigned", action="store_true")
    args = ap.parse_args()
    sys.stdout.reconfigure(errors="backslashreplace")
    try:
        args.func(Document(args.repo, args.out), args)
    except Failure as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())

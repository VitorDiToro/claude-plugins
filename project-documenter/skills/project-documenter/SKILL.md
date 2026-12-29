---
name: project-documenter
description: "Use when the user asks to document a project, repository or codebase as a PDF, LaTeX or Markdown document: technical documentation or onboarding material for developers, or an overview to present a project to a manager, product owner or another team. Also use to update, rebuild or change a document already in docs/project-docs/."
metadata:
  version: 1.0.0
  updated: "2026-12-29"
---

# Project Documenter

Write a document about a project from its code, as LaTeX and PDF or as Markdown. An independent agent checks each section while you write the next.

`SKILL` is the base directory of this skill, `REPO` the project, `DOC` the folder of the document. Speak to the user in the language of the conversation.

## 1. Settle the request

**Type.** The request names the type when it says *technical* (or: for developers, onboarding, code review), *overview* (or: for a manager, a product owner, another team) or *both*. If it does not, your next action is this question, before you read the project:

> Which document do you want?
> - **Technical**: for a new developer or a reviewer. How the project works and how to change it.
> - **Overview**: for a manager, a product owner or another team. Purpose, features and how the parts work together.
> - **Both**: first the technical document, then the overview.

Ask with `AskUserQuestion`. Without this tool, your answer is the question with the three options, and you stop there. "Document this", "PDF" and "quickly" do not name the type.

**Everything else has a default. Do not ask.**

| | Default | Changes when the user |
|---|---|---|
| Language of the document | English | names a language for the document. A request written in Portuguese does not name one |
| Format | LaTeX and PDF | says Markdown or `.md`: then no `.tex` and no PDF |
| Diagrams | Graphviz and TikZ | says draw.io or editable diagrams |
| Screenshots | None. Do not start the project to make images | asks for screenshots: then follow "Screenshots" in `SKILL/references/diagrams.md` |

`DOC` is `REPO/docs/project-docs/technical` or `.../overview`. In Markdown, `technical-md` or `overview-md`.

## 2. Prepare

1. If `DOC/manifest.json` exists, read `SKILL/references/updating.md` and follow it.
2. Read `SKILL/references/technical.md` or `overview.md`, then `writing-style.md` and `diagrams.md`.
3. `bash SKILL/scripts/build.sh --check latex` (or `markdown`; add `drawio` for draw.io diagrams) names the missing tools.
   - `latex`: ask permission to download Tectonic to `~/.local/bin` (26 MB, no `sudo`), then run `bash SKILL/scripts/install_tectonic.sh`. If the answer is no, deliver the sources without a PDF.
   - Other tools: give the user the command that installs them. Without Graphviz, draw with TikZ or Mermaid.

## 3. Read the project

Read README, manifests, entry points, configuration, CI and central sources. Write notes with `path:line` in a new folder outside `REPO` (`mktemp -d`). The notes have names of secrets, never values.

When a document and the code disagree, the code is right. If the purpose of the project is not clear, or the repository has several projects, ask.

## 4. Write and check, section by section

```bash
python3 SKILL/scripts/docproject.py init --repo REPO --out DOC --profile technical --format latex \
  --language en --title "NAME" --subtitle "Technical documentation"
```

For each section, a file `DOC/sections/NN-name.tex` (or `.md`):

1. Write the section and its diagrams.
2. `python3 SKILL/scripts/docproject.py record --repo REPO --out DOC --section NN-name --unverified --sources FILES`, with the project files that the section describes.
3. Start the agent `project-documenter:doc-verifier` in the background with this request, without your notes:

   ```
   Section: DOC/sections/NN-name.tex
   Diagrams and images: ...
   Repository: REPO
   Profile: technical
   Language: en
   Checker: SKILL/scripts/check_section.py
   Recorded sources: ...
   ```
4. Write the next section now. Do not wait for the report.
5. When a report arrives, compare each problem with the code, correct the section, and run `record` with `--rewritten FILES` for what you changed. Add the missing sources with `--sources`, which replaces the list.
   - You corrected a `fact` or `diagram` problem: keep `--unverified`, and start the verifier once more. After this second report, correct and record without `--unverified`.
   - Any other case: record without `--unverified`.

If a verifier fails twice, the section stays unverified.

## 5. Finish

1. Wait for all verifiers, also the second ones.
2. `python3 SKILL/scripts/docproject.py finish --repo REPO --out DOC`. It refuses what is not ready, and says why.
3. `bash DOC/build.sh`. Correct the warnings that it prints.
4. LaTeX: make images of the pages (`pdftoppm -r 60 -png`) and look at all. Correct cut diagrams, wide tables and small text, `record --rewritten`, build again.
5. Delete your notes folder. Tell the user: the path of the document, the sections and warnings that stay open, the conflicts between documents and code, and that diagrams can become editable draw.io files on request.

If a build still fails, show the error and say that there is no PDF.

## 6. Both

One document at a time. Do sections 3 to 5 for the technical document. While its verifiers work, wait. When its PDF is built and you looked at the pages, do sections 4 and 5 for the overview, with the same notes and new text.

## Rules

- Write only in `REPO/docs/project-docs/` and in your notes folder. Do not commit and do not change the project.
- When the user is in a hurry, write fewer sections, and say which ones are missing. Each one still goes to the verifier.
- Private data, in text, diagrams, images and code:

| | Technical | Overview |
|---|---|---|
| Passwords, tokens, keys, user names, e-mails | Never | Never |
| Internal IPs, server names, internal URLs | Yes | No. Use the role: "build server" |

In a code excerpt, write `<redacted>` (in the language of the document) in place of the value, and change nothing else.

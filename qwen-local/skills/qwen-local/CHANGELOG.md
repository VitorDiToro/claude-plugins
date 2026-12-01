# Changelog

All notable changes to the `qwen-local` skill are recorded here.
Format loosely follows [Keep a Changelog](https://keepachangelog.com);
the `metadata.version` / `metadata.updated` fields in `SKILL.md` frontmatter point to the latest entry.

## 1.0.0 - 2026-12-01

### Added
- Initial skill on when to have the local model read for Claude: `qwen_run` instead of Bash for
  long command output, `qwen_read_files` instead of Read for long documents or many files, and
  `output_path` / `mode="transformar"` for long results written straight to a file, with the
  time warning for generation.
- Rules: never pass content already in context, nor Read or extract a long document before
  delegating it; man pages through `qwen_run("man <name>")`; specific instructions that ask for
  the supporting lines; follow-ups through the saved log; verify cited lines before acting;
  generated files reported as not fully reviewed; `overwrite=true` only for files the plugin wrote
  or the user said to replace, with `output_path` outside the input folders; environment
  (`venv`/`export` inline, `cwd`, absolute `output_path` with `cwd`); `qwen_run` only for commands
  Claude would run with Bash anyway, never to get around a denied or prompting Bash command; no
  secrets through `qwen_run`; no programming delegated; continue without the plugin when the
  local model is unavailable, without rerunning the command.
- How to read a result's header and act on its notes (`local-model-unavailable`,
  `local-model-empty-reply`, which keeps the plugin in use, `answer-not-shorter`, `too-large`,
  `write-failed`, `output-truncated-64MiB`, answers cut short) and the list of files not read.
- Discovery validated with subagent tests: fires on long test runs, questions about a long PDF and
  translating a folder of docs; stays quiet on text revision and bug fixing.

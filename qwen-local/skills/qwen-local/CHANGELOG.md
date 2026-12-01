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
- Rules: never pass content already in context; specific instructions that ask for the supporting
  lines; follow-ups through the saved log; verify cited lines before acting; generated files
  reported as not fully reviewed; environment (`venv`/`export` inline, `cwd`, absolute
  `output_path` with `cwd`); no secrets through `qwen_run`; no programming delegated; continue
  without the plugin when the local model is unavailable, without rerunning the command.
- How to read a result's header and act on its notes (`local-model-unavailable`, `too-large`,
  `write-failed`, `output-truncated-64MiB`, answers cut short).
- Discovery validated with subagent tests: fires on long test runs, questions about a long PDF and
  translating a folder of docs; stays quiet on text revision and bug fixing.

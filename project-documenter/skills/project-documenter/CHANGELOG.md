# Changelog

All notable changes to the `project-documenter` skill are recorded here.
Format loosely follows [Keep a Changelog](https://keepachangelog.com);
the `version` / `updated` fields in `SKILL.md` frontmatter point to the latest entry.

## 1.0.0 - 2026-12-29

### Added
- First version, adapted for Claude Code from the "Project Documenter" skill of
  [github/awesome-copilot](https://github.com/github/awesome-copilot) (MIT).
- Two documents: technical (developers) and overview (managers, product owners, other teams).
- LaTeX compiled to PDF, or Markdown on request.
- Section-by-section verification by the `doc-verifier` agent.
- Updates based on file hashes, with user edits kept.
- Graphviz and TikZ diagrams, and editable draw.io diagrams on request.

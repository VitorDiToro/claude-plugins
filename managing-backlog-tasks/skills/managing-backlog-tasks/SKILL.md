---
name: managing-backlog-tasks
description: Use when a project has a backlog/ folder, or the user asks to add, track, plan, start, finish, cancel, reject or drop a task, idea, bug or to-do; when starting superpowers work (brainstorming, spec, plan, execution) on a backlog task; also when review findings, deferred items or open questions should be recorded for later.
metadata:
  version: "1.0.0"
---

# Managing Backlog Tasks

## Overview

Work is tracked in `backlog/` at the repo root, **one Markdown file per task** (compatible with the [task-viewer](https://github.com/VitorDiToro/task-viewer) TUI board). Every task has the same frontmatter and the same three sections. The task says why, what and the high-level steps; the detailed design and plan live in superpowers documents that the task links to. A refused task is never deleted or archived: it stays in place with its reason.

## File

- Path: `backlog/<id>-<slug>.md`, e.g. `backlog/task-4-suporte-a-modo-escuro.md`. Slug = title, lowercase, accents removed, words joined by `-`.
- Id: `task-N`, N = highest id in `backlog/` + 1. Ids are never reused, even when a number is missing.
- If `backlog/README.md` is missing or differs from this skill's `README-template.md`, overwrite it with the template as is (it only documents the format). The README is always in English, whatever the tasks' language.
- Language of titles and body text: the existing tasks' language; with no tasks, the user's language. Field names, section headings and the `TBD — needs analysis` marker stay exactly as below.
- `created_date`: local time now (`date '+%Y-%m-%d %H:%M'`).
- Older tasks with a missing field or an `## Implementation Plan` heading: bring them to this template when you edit them.

## Template (every task, every field, every section)

```markdown
---
id: task-N
title: Short title
status: To Do
assignee: []
created_date: 'YYYY-MM-DD HH:MM'
labels: []
dependencies: []
priority: medium
child_of: ''
related_to: []
SP-spec: ''
SP-plans: []
---

## Description

Why: the problem or motivation, and its context.

## Acceptance Criteria

- [ ] #1 observable, checkable outcome
- [ ] #2 ...

## Implementation Steps

1. High-level step: what gets done, not how.
```

| Field | Meaning |
|---|---|
| `assignee` | `@name` of the developer responsible, quoted (`['@vitor']`; a bare `@` breaks YAML); `[]` while unassigned. Don't guess a name |
| `labels` | Optional (`[]` is fine). Reuse existing labels; add a new short lowercase one only when none fits |
| `priority` | `high`, `medium` or `low`; `medium` unless the user or the context says otherwise |
| `dependencies` | Tasks that must be **finished before** this one starts. Origin or affinity is not a dependency |
| `child_of` | The single task this one was generated from (follow-up, deferred finding, split-off part); `''` otherwise |
| `related_to` | Every other link: the parent lists its children here, plus tasks strongly related without an order between them. Always written on both sides |
| `SP-spec` | Path of the superpowers spec (design doc) for this task; `''` until one exists |
| `SP-plans` | Paths of the superpowers implementation plans for this task, in order |

**Description and Acceptance Criteria are always filled.** For a thin request, draft the criteria from what "done" visibly means and mark missing information in the Description as `Open: ...`.

**Implementation Steps** is a short outline, at most about 7 lines, each naming an outcome ("Export profile to APO text", "Add the CLI command"), with no file names, function names, flags or code. When the way to do it is not yet understood (the user says they don't know how, or it needs investigation), the whole section is:

```markdown
## Implementation Steps

TBD — needs analysis
```

Replace the marker with the outline once the approach is understood. The detailed how belongs in the superpowers plan, never in the task.

## Linking tasks

- New task generated from another one: in the new task `child_of: task-P`; in task-P add the new id to `related_to`. Add `dependencies` only if the parent really must finish first.
- Two related tasks: add each id to the other's `related_to`.

## Working on a task with superpowers

| Moment | Update the task |
|---|---|
| Work starts | `status: In Progress`. Give the task file to `superpowers:brainstorming` as the request: Description is the why, Acceptance Criteria the what, Implementation Steps the starting outline |
| Spec written | `SP-spec:` its path. Add `Backlog task: task-N` near the top of the spec |
| Plan written | Append its path to `SP-plans`. Add `Backlog task: task-N` near the top of the plan |
| During execution | Nothing. Progress lives in the plan and its ledger; the task's steps are not ticked or rewritten |
| Findings deferred by the review, follow-ups, open questions | One new task each, `child_of` this task, listed in its `related_to` |
| Branch finished (merged or PR) | `status: Done`, tick the criteria that were met |
| Brainstorming decides not to do it | `Refused`, with the reason |

One spec may serve several tasks: each lists the same `SP-spec`.

## Status

| Status | When | Also do |
|---|---|---|
| `To Do` | recorded, not started | |
| `In Progress` | work has started (a new task may be created directly in this status) | |
| `Done` | finished | tick the criteria that were met (`- [x]`) |
| `Refused` | the user decided not to do it | add `## Reason for refusal` with the user's reason |

**Refusal:** change `status: Refused` and append at the end of the file:

```markdown
## Reason for refusal

YYYY-MM-DD: <why, in the user's terms and the task's language; include any alternative that made it unnecessary>.
```

Keep the file where it is, under the same name. No `archive/` folder, no deletion, no "Implementation Notes" in place of the section, and no leaving the status at `To Do`.

## Common Mistakes

| Mistake | Fix |
|---|---|
| Spec or plan path written in the Description | `SP-spec` / `SP-plans` in the frontmatter |
| Marking steps "done" or copying plan detail into the task | Steps stay a high-level outline; progress lives in the plan |
| Inventing detailed steps when the user doesn't know how | `TBD — needs analysis` |
| Using `dependencies` to say where a task came from | `child_of` in the child, `related_to` in the parent |
| Linking only one side | Update both files |
| Moving a refused task to `archive/` or deleting it | Leave it, `status: Refused`, plus `## Reason for refusal` |
| Leaving out the criteria "so as not to invent requirements" | Draft them and mark `Open:` points |
| Filling a gap in the numbering | Highest id + 1 |
| Marking a task Done without touching the checkboxes | Tick what was met; leave the rest unticked and say why |

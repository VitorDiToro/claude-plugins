# Backlog

One task per file: `backlog/<id>-<slug>.md` (e.g. `task-4-dark-mode.md`). Id `task-N` = highest existing id + 1, never reused. Slug = title in lowercase, no accents, words joined by `-`.

## Task format

```markdown
---
id: task-N
title: Short title
status: To Do            # To Do | In Progress | Done | Refused
assignee: []             # '@name' of the developer responsible for the task; [] if unassigned
created_date: 'YYYY-MM-DD HH:MM'
labels: []               # optional; reuse existing labels when one fits
dependencies: []         # tasks that must be finished before this one starts
priority: medium         # high | medium | low
child_of: ''             # the task this one was generated from (follow-up, deferred finding)
related_to: []           # other links, written on both sides: a parent lists its children; related tasks with no order
SP-spec: ''              # path of the superpowers spec for this task
SP-plans: []             # paths of the superpowers plans for this task
---

## Description
Why: the problem or motivation.

## Acceptance Criteria
- [ ] #1 observable, checkable outcome

## Implementation Steps
1. High-level step: what gets done, not how.
```

Every task has all fields and all three sections (`labels` may stay empty). Quote the assignee, e.g. `assignee: ['@vitor']`: in YAML a bare `@` can't start a value. Missing information goes in the Description as `Open: ...`.

Implementation Steps is a high-level outline (no files, functions or code). While the approach is unknown, the section is just `TBD — needs analysis`. The detailed design and plan live in superpowers documents, linked through `SP-spec` and `SP-plans`; the spec and plans name the task back (`Backlog task: task-N`).

## Refused tasks

A refused task is never deleted or archived. It gets `status: Refused` and a final section:

```markdown
## Reason for refusal

YYYY-MM-DD: why it was refused, and any alternative that made it unnecessary.
```

So when the idea comes back, we know it was considered and why it was dropped.

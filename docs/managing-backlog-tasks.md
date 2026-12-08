# managing-backlog-tasks

> 🌐 **Bilingual** — English first, Português logo abaixo. [→ Pular para o português](#portugues)

## English

`managing-backlog-tasks` manages project tasks as **one Markdown file per task** inside `backlog/` at the repository root, integrated with the `superpowers` workflow (`brainstorming`, specs, plans, and execution).

The task format is designed to be visualized and navigated with **[task-viewer](https://github.com/VitorDiToro/task-viewer)** — a TUI Kanban board viewer for `backlog/` Markdown files.

### When it triggers

- When a repository has a `backlog/` directory.
- When you ask to add, track, plan, start, finish, cancel, reject, or drop a task, idea, bug, or to-do.
- When starting `superpowers` work on a backlog task, or recording review findings, deferred items, or open questions.

### Task format & workflow

- Files live at `backlog/task-N-<slug>.md` with sequential IDs (`task-1`, `task-2`, …) that are never reused.
- Every task includes YAML frontmatter (`id`, `title`, `status`, `assignee`, `created_date`, `labels`, `dependencies`, `priority`, `child_of`, `related_to`, `SP-spec`, `SP-plans`) and three sections (`Description`, `Acceptance Criteria`, `Implementation Steps`).
- Refused tasks are never deleted or archived: they keep `status: Refused` and append `## Reason for refusal`.
- Automatically keeps `backlog/README.md` synced with `README-template.md`.

### Companion TUI Board

- **[VitorDiToro/task-viewer](https://github.com/VitorDiToro/task-viewer)** — TUI board viewer for task-per-file Markdown backlogs (`task-trail` format).

---

<a name="portugues"></a>

## Português

A skill `managing-backlog-tasks` gerencia tarefas do projeto usando **um arquivo Markdown por task** dentro de `backlog/` na raiz do repositório, integrada ao fluxo do `superpowers` (`brainstorming`, specs, planos e execução).

O formato das tasks é compatível com o **[task-viewer](https://github.com/VitorDiToro/task-viewer)** — um visualizador Kanban em TUI para backlogs em Markdown.

### Quando é acionada

- Quando o repositório possui uma pasta `backlog/`.
- Quando você pede para adicionar, acompanhar, planejar, iniciar, concluir, cancelar, recusar ou descartar uma task, ideia, bug ou to-do.
- Ao iniciar trabalho com `superpowers` em uma task do backlog, ou ao registrar achados de review, itens adiados ou dúvidas em aberto.

### Formato e fluxo

- Os arquivos ficam em `backlog/task-N-<slug>.md` com IDs sequenciais (`task-1`, `task-2`, …) nunca reutilizados.
- Cada task contém frontmatter YAML (`id`, `title`, `status`, `assignee`, `created_date`, `labels`, `dependencies`, `priority`, `child_of`, `related_to`, `SP-spec`, `SP-plans`) e três seções (`Description`, `Acceptance Criteria`, `Implementation Steps`).
- Tasks recusadas nunca são apagadas ou arquivadas: recebem `status: Refused` e a seção `## Reason for refusal`.
- Mantém o `backlog/README.md` sincronizado com o `README-template.md`.

### Visualizador TUI complementar

- **[VitorDiToro/task-viewer](https://github.com/VitorDiToro/task-viewer)** — TUI board viewer para backlogs Markdown com um arquivo por task.

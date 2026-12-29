# ditoro-plugins

> 🌐 **This README is bilingual — English first, Português logo abaixo.**
> [→ Pular para a versão em português](#portugues)

Personal plugin marketplace for [Claude Code](https://code.claude.com).

## English

### Plugins

| Plugin          | Version | Description                                                        | Details |
|-----------------|---------|--------------------------------------------------------------------|---------|
| `commit-helper` | 1.1.1   | Generates Conventional Commits messages from your staged changes.  | [docs/commit-helper.md](docs/commit-helper.md) |
| `desrobotizar`  | 2.0.1   | Removes AI-writing tells from Brazilian Portuguese text (40 patterns). | [docs/desrobotizar.md](docs/desrobotizar.md) *(pt-BR)* |
| `revisor-academico` | 2.0.0 | Editorial review of academic LaTeX reports: recognizes ABNT and institutional variants (such as Inatel's), otherwise follows the document's own pattern. Flags LaTeX, grammar, terminology, structure and technical-content issues as Markdown, without changing the sources. | [docs/revisor-academico.md](docs/revisor-academico.md) *(pt-BR)* |
| `qwen-local` | 1.0.0 | Saves Claude usage by having a local model (llama-server) read long command output, logs and local documents: Claude gets only the answer and the path to the full material, and long results such as summaries and translations go straight to a file. | [docs/qwen-local.md](docs/qwen-local.md) |
| `managing-backlog-tasks` | 1.0.0 | Manages one-task-per-file Markdown backlogs in `backlog/` integrated with `superpowers` (compatible with the [task-viewer](https://github.com/VitorDiToro/task-viewer) TUI board). | [docs/managing-backlog-tasks.md](docs/managing-backlog-tasks.md) |
| `project-documenter` | 1.0.0 | Documents any software project as LaTeX/PDF or Markdown, for developers (technical) or for managers and product owners (overview), with diagrams, a parallel check of each section against the code, and updates of only what changed. | [docs/project-documenter.md](docs/project-documenter.md) |

### Installation

```
/plugin marketplace add VitorDiToro/claude-plugins
/plugin install commit-helper@ditoro-plugins
/plugin install desrobotizar@ditoro-plugins
/plugin install revisor-academico@ditoro-plugins
/plugin install qwen-local@ditoro-plugins
/plugin install managing-backlog-tasks@ditoro-plugins
/plugin install project-documenter@ditoro-plugins
```

`qwen-local` needs a local model server and a few command-line tools: see its
[prerequisites](docs/qwen-local.md#prerequisites).

`project-documenter` needs Graphviz and, for PDFs, a LaTeX engine. It was not designed for Windows:
see its [requirements](docs/project-documenter.md#requirements).

### Updating

After a new release, update your machines with:

```
/plugin marketplace update ditoro-plugins
```

Or open the interactive manager with `/plugin`.

### For developers

Repository structure, versioning, the release workflow, local testing, and how to add a new plugin
live in **[docs/development.md](docs/development.md)**.

> Repository: https://github.com/VitorDiToro/claude-plugins

---

<a name="portugues"></a>

## Português

Marketplace pessoal de plugins do [Claude Code](https://code.claude.com).

### Plugins

| Plugin          | Versão | Descrição                                                              | Detalhes |
|-----------------|--------|------------------------------------------------------------------------|----------|
| `commit-helper` | 1.1.1  | Gera mensagens no padrão Conventional Commits a partir do seu stage.   | [docs/commit-helper.md](docs/commit-helper.md) |
| `desrobotizar`  | 2.0.1  | Remove sinais de escrita gerada por IA em textos em pt-BR (40 padrões). | [docs/desrobotizar.md](docs/desrobotizar.md) |
| `revisor-academico` | 2.0.0 | Revisão editorial de relatórios acadêmicos em LaTeX: reconhece a ABNT e variações institucionais (como a do Inatel) e, quando nenhuma se aplica, segue o padrão do próprio documento. Aponta problemas de LaTeX, gramática, terminologia, estrutura e conteúdo técnico em Markdown, sem alterar os arquivos-fonte. | [docs/revisor-academico.md](docs/revisor-academico.md) |
| `qwen-local` | 1.0.0 | Economiza o limite de uso do Claude delegando a um modelo local (llama-server) a leitura de saídas longas de comandos, logs e documentos locais: o Claude recebe só a resposta e o caminho do material completo, e resultados longos, como resumos e traduções, vão direto para um arquivo. | [docs/qwen-local.md](docs/qwen-local.md) |
| `managing-backlog-tasks` | 1.0.0 | Gerencia tasks em arquivos Markdown individuais na pasta `backlog/` integradas ao fluxo `superpowers` (compatível com o TUI board [task-viewer](https://github.com/VitorDiToro/task-viewer)). | [docs/managing-backlog-tasks.md](docs/managing-backlog-tasks.md) |
| `project-documenter` | 1.0.0 | Documenta qualquer projeto de software em LaTeX/PDF ou em Markdown, para devs (técnico) ou para gestores e product owners (overview), com diagramas, conferência de cada seção com o código em paralelo e atualização só do que mudou. | [docs/project-documenter.md](docs/project-documenter.md) |

### Instalação

```
/plugin marketplace add VitorDiToro/claude-plugins
/plugin install commit-helper@ditoro-plugins
/plugin install desrobotizar@ditoro-plugins
/plugin install revisor-academico@ditoro-plugins
/plugin install qwen-local@ditoro-plugins
/plugin install managing-backlog-tasks@ditoro-plugins
/plugin install project-documenter@ditoro-plugins
```

O `qwen-local` precisa de um servidor de modelo local e de algumas ferramentas de linha de
comando: veja os [pré-requisitos](docs/qwen-local.md#pré-requisitos).

O `project-documenter` precisa do Graphviz e, para PDFs, de um compilador LaTeX. Não foi pensado para
Windows: veja os [requisitos](docs/project-documenter.md#requisitos).

### Atualizar

Depois de um novo release, atualize nas máquinas com:

```
/plugin marketplace update ditoro-plugins
```

Ou abra o gerenciador interativo com `/plugin`.

### Para desenvolvedores

A estrutura do repositório, o versionamento, o fluxo de publicação, o teste local e como adicionar
um novo plugin estão em **[docs/development.md](docs/development.md)** (em inglês).

> Repositório: https://github.com/VitorDiToro/claude-plugins

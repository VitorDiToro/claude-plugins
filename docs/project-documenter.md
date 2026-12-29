# project-documenter

> 🌐 **Bilingual** — English first, Português logo abaixo. [→ Pular para o português](#portugues)

## English

A [Claude Code](https://code.claude.com) plugin that writes a document about a project from its code. An independent agent checks each section against the code while Claude writes the next one.

| Document | For | Content |
|---|---|---|
| **Technical** | A new developer, or a developer who reviews a part of the project | How to run it, architecture, main flows, components, data, deployment, how to extend it, rules and traps, code map |
| **Overview** | A manager, a product owner or another team | Purpose, main features, architecture, how the parts work together, the main flow, current state and limits |

> Installation is in the [README](../README.md) (`/plugin install project-documenter@ditoro-plugins`).

### Usage

Ask in your own words, in any language:

- "Document this project." Claude asks which document you want: technical, overview or both.
- "Write the technical documentation in Portuguese."
- "Make an overview for our product owner, with editable draw.io diagrams."
- "Update the documentation." Only the sections whose files changed are written again.
- "Write the technical documentation in Markdown." This makes no LaTeX and no PDF.
- "Add screenshots of the application to the documentation."

| | Default | To change it |
|---|---|---|
| Language | English | Name another language |
| Format | LaTeX, compiled to PDF | Ask for Markdown |
| Diagrams | Graphviz and TikZ | Ask for draw.io, for all diagrams or for some |
| Screenshots | None | Ask for them |

The text follows the structure rules of ASD-STE100 (Simplified Technical English): short sentences, one term for each concept, active voice. It does not use the closed dictionary of the standard.

### Output

```
docs/project-docs/
├── .gitignore
├── technical/              (technical-md/ for Markdown)
│   ├── technical.pdf       not in git
│   ├── technical.tex       main file
│   ├── projectdoc.sty      page style
│   ├── sections/           one file for each section
│   ├── diagrams/           .dot and .drawio sources
│   ├── images/
│   ├── manifest.json       hashes of the files that each section comes from
│   ├── build.sh            rebuilds the PDF without Claude
│   └── previous/           replaced texts, not in git
└── overview/               (overview-md/ for Markdown)
```

The `.gitignore` lets in only the sources: LaTeX or Markdown, images, `.drawio`, `.dot`, SVG, `build.sh` and `manifest.json`. The plugin does not commit and does not change other files of your project.

**Editing by hand.** Change a `.tex`, `.dot` or `.drawio` file, then run `bash build.sh`. When a `.drawio` file exists, it is the source of its diagram. An update keeps your edited diagrams and tells you when one no longer agrees with the code. Before it changes a section that you edited, it copies your text to `previous/`.

**Private data.** Passwords, tokens, user names and e-mails do not enter the documents. Internal addresses and server names enter only the technical document. Review a document before you share it.

### Requirements

| Tool | Necessary for |
|---|---|
| Python 3.10 or later, Bash | Everything |
| Graphviz (`dot`) | Diagrams |
| TeX Live with `latexmk` and XeTeX, or [Tectonic](https://tectonic-typesetting.github.io) | PDF only. If you have none, Claude asks for permission to download Tectonic to `~/.local/bin`, without `sudo`. The first build with Tectonic downloads LaTeX packages |
| The draw.io application, or Chrome, Chromium or Edge with internet access | `.drawio` diagrams only |
| Poppler (`pdftoppm`, `pdftocairo`) | Claude looks at the pages of the PDF. Necessary for `.drawio` diagrams in Markdown |

> **Windows:** This plugin was not designed for Windows. Its scripts use Bash and Unix paths, so it would probably need to be adapted to run there.

**Time and cost.** In the tests with Opus, a technical document with 24 pages, about a project with 2,000 lines of code, took 8 minutes and US$ 10 at API prices. An overview with 10 pages took 5 minutes and US$ 7. The independent checks are about half of this. An update with nothing to change took seconds and US$ 0.17, and an update after a small change took 3 minutes and about US$ 2.

It was tested on Linux with Tectonic and Chrome. It should work on macOS, with TeX Live and with the draw.io application, but these were not tested.

### Development

```bash
cd project-documenter/skills/project-documenter/scripts && python3 -m unittest
```

### Credits

Adapted for Claude Code from the "Project Documenter" skill of [github/awesome-copilot](https://github.com/github/awesome-copilot), MIT license. See [LICENSE](../project-documenter/LICENSE).

---

<a name="portugues"></a>

## Português

Plugin do [Claude Code](https://code.claude.com) que escreve um documento sobre um projeto a partir do código. Um agente independente confere cada seção com o código enquanto o Claude escreve a próxima.

| Documento | Para quem | Conteúdo |
|---|---|---|
| **Técnico** | Dev novo no projeto, ou dev revisando uma parte dele | Como rodar, arquitetura, fluxos principais, componentes, dados, deploy, como estender, regras e armadilhas, mapa do código |
| **Overview** | Gerente, product owner ou outro time | Propósito, principais funcionalidades, arquitetura, como as partes se integram, fluxo principal, estado atual e limites |

> A instalação está no [README](../README.md) (`/plugin install project-documenter@ditoro-plugins`).

### Uso

Peça com as suas palavras, em qualquer idioma:

- "Documenta esse projeto." O Claude pergunta qual documento você quer: técnico, overview ou ambos.
- "Gera a documentação técnica em português."
- "Faz um overview pro nosso product owner, com diagramas editáveis no draw.io."
- "Atualiza a documentação." Só as seções cujos arquivos mudaram são reescritas.
- "Gera a documentação técnica em markdown." Nesse caso não há LaTeX nem PDF.
- "Coloca capturas de tela do programa na documentação."

| | Padrão | Para mudar |
|---|---|---|
| Idioma | Inglês, mesmo que a conversa seja em português | Diga o idioma do documento |
| Formato | LaTeX, compilado em PDF | Peça Markdown |
| Diagramas | Graphviz e TikZ | Peça draw.io, para todos ou só para alguns |
| Screenshots | Nenhum | Peça |

O texto segue as regras de estrutura do ASD-STE100 (inglês técnico simplificado): frases curtas, um termo para cada conceito, voz ativa. O dicionário fechado da norma não é usado.

### Saída

A estrutura de pastas é a mostrada [acima](#output), dentro de `docs/project-docs/`.

O `.gitignore` libera só os fontes: LaTeX ou Markdown, imagens, `.drawio`, `.dot`, SVG, `build.sh` e `manifest.json`. PDFs e arquivos intermediários ficam de fora. O plugin não faz commit e não altera outros arquivos do seu projeto.

**Edição manual.** Altere um `.tex`, `.dot` ou `.drawio` e rode `bash build.sh`. Quando existe um `.drawio`, ele é a fonte daquele diagrama. A atualização mantém os diagramas que você editou e avisa quando algum não bate mais com o código. Antes de mudar uma seção que você editou, ela copia o seu texto para `previous/`.

**Dados sensíveis.** Senhas, tokens, nomes de usuário e e-mails não entram nos documentos. Endereços internos e nomes de servidores entram só no técnico. Revise o documento antes de compartilhar.

### Requisitos

| Ferramenta | Necessária para |
|---|---|
| Python 3.10 ou mais novo, Bash | Tudo |
| Graphviz (`dot`) | Diagramas |
| TeX Live com `latexmk` e XeTeX, ou [Tectonic](https://tectonic-typesetting.github.io) | Só para PDF. Se faltarem os dois, o Claude pede permissão para baixar o Tectonic em `~/.local/bin`, sem `sudo`. A primeira compilação com o Tectonic baixa pacotes LaTeX |
| Aplicativo draw.io, ou Chrome, Chromium ou Edge com internet | Só para diagramas `.drawio` |
| Poppler (`pdftoppm`, `pdftocairo`) | O Claude confere as páginas do PDF. Necessário para diagramas `.drawio` em Markdown |

> **Windows:** Este plugin não foi pensado para Windows. Os scripts usam Bash e caminhos Unix, então ele provavelmente precisaria ser adaptado para rodar lá.

**Tempo e custo.** Nos testes com o Opus, um documento técnico de 24 páginas, sobre um projeto de 2 mil linhas, levou 8 minutos e custou US$ 10 a preço de API. Um overview de 10 páginas levou 5 minutos e custou US$ 7. As conferências independentes são cerca de metade disso. Uma atualização sem nada a mudar levou segundos e US$ 0,17, e depois de uma mudança pequena, 3 minutos e cerca de US$ 2.

Foi testado em Linux com Tectonic e Chrome. Deve funcionar no macOS, com TeX Live e com o aplicativo do draw.io, mas isso não foi testado.

### Desenvolvimento

```bash
cd project-documenter/skills/project-documenter/scripts && python3 -m unittest
```

### Créditos

Adaptado para o Claude Code a partir da skill "Project Documenter" do [github/awesome-copilot](https://github.com/github/awesome-copilot), licença MIT. Veja [LICENSE](../project-documenter/LICENSE).

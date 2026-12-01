# qwen-local

> 🌐 **Bilingual** — English first, Português logo abaixo. [→ Pular para o português](#portugues)

## English

`qwen-local` lets Claude hand long reading to a local model, to spend less of your Claude usage
limit. Claude runs a command, or points at files, and gets back only the local model's answer to
what it asked, plus the path to the full material. Long results (a summary, a translation) can go
straight to a file. The text itself never passes through Claude: the tools take **commands and
paths, never content**.

The plugin ships an MCP server (`qwen-local/mcp/server.py`, Python standard library only) and a
skill that tells Claude when to delegate. The local model is the OpenAI-compatible server that
answers on `QWEN_LOCAL_URL` (by default a `llama-server` on `http://127.0.0.1:8080` with a
128K-token context). When it does not answer, the tools step aside and Claude works as if the
plugin were not installed.

> Installation is in the [README](../README.md) (`/plugin install qwen-local@ditoro-plugins`).

### The tools

| Tool | What it does |
|---|---|
| `qwen_run(command, instruction, cwd?, timeout_s?, think?, output_path?, overwrite?)` | Runs a bash command line (with your `~/.bashrc`, stdin from `/dev/null`, stdout and stderr in one stream), saves the cleaned output to a log, and returns the model's answer to `instruction` about it. Output of up to 7000 characters comes back as it is, without the model (unless `output_path` is set). |
| `qwen_read_files(paths, instruction, think?, output_path?, mode?, overwrite?)` | Reads files, folders and globs (text, Markdown, LaTeX, logs, code, `.gz`/`.xz`/`.bz2`, PDF, `.docx`/`.odt`/`.epub`/`.html`/`.rst`) and returns the model's answer. `mode="transformar"` rewrites the material piece by piece (translate, reformat) into `output_path`, one output file per input file. |
| `qwen_status()` | Whether the model server answers, the model and its context size, and which converters are installed or missing, with the package that provides each. |

- Every result starts with a `[qwen-local]` header of `key=value` pairs; keys without a value are
  left out. `qwen_run` gives `exit` (the exit code, `timeout` or `cancelled`; death by signal n
  is 128+n), `source`, `log`, `lines`, `chars`, `tokens~`, `parts`, `written` and `note`.
  `qwen_read_files` gives the same without `exit`, and with `files` (the number of files read)
  after `log`. `source` is `local-model`, `raw` or `none`; `log` is the path of the full material;
  `tokens~` is a quick estimate at 3.5 characters per token. In the default mode (`consolidar`)
  the model quotes the lines its answer comes from (`L123: …`), and a second line asks Claude to
  check them in the log before acting; in `transformar`, whose output cites no lines, it asks
  Claude to spot-check passages of the written files.
- `output_path` writes the result to a file instead of returning it; only its size and a sample
  of ~300 characters come back. An existing file is refused unless `overwrite` is set; folders
  on the way are created; sensitive targets are always refused, and so is a target that is one of
  the files being read, even with `overwrite`. In `transformar`, folder walks and globs leave out
  the output folder, so a rerun into a folder inside the input does not read its earlier output.
- Material too large for one request is read in parts of ~80K tokens (~40K in `transformar`),
  with the same instruction, and the partial answers are joined in a final request. Part sizes
  use the token count of the model server itself when it offers `POST /tokenize` (llama-server
  does; material over 1 MB is measured on three evenly spaced samples of 200,000 characters),
  with a 10% margin; otherwise they use the estimate of 3.5 characters per token. A part the
  server still refuses as too long for its context is split in two and sent again. Material that
  needs more than 8 parts (`QWEN_LOCAL_MAX_PARTS`), counting those splits, gets no answer
  (`note=too-large`): the result gives its token count, measured the same way, and says to narrow
  the command or point at fewer files.
- Material far beyond that is refused before it is read, copied or measured (`note=too-large`):
  anything over 4 characters per token of those parts, 2,560,000 characters with 8 parts.
  `qwen_read_files` adds up the size on disk of the files read as plain text before reading any,
  stops decompressing a `.gz`/`.xz`/`.bz2` file at that bound, and stops as soon as the converted
  text of PDFs and documents passes it; this counts all the files of a call, in `transformar`
  too, and nothing is saved to a log. `qwen_run` refuses output over it before numbering it; the
  output stays in its log.
- When the model is unavailable, or fails partway, there is no partial answer and nothing
  partial is written: `qwen_run` returns the output as Bash would (whole up to ~30,000
  characters; above that, the first 2,000 and the log path), and `qwen_read_files` lists the
  files for Claude to read normally (at most 50; the full list is in `runs.jsonl`). In
  `transformar` with several input files, a model failure, or a file that turns out too large
  partway (`note=too-large`), stops the run: the files finished before it stay written, and the
  rest are listed as "Not written".
- When the model is up but answers with nothing (often because, with `think`, its reasoning used
  the whole output budget), the result is the same as when it is unavailable, with
  `note=local-model-empty-reply`, but it says the plugin can still be used: retry with
  `think=false` or a narrower request. With `think`, every request gets 8,192 more output tokens
  for the reasoning.
- When `qwen_run`'s output is up to ~30,000 characters and the model's answer is no shorter, the
  output comes back as it is (`source=raw`, `note=answer-not-shorter`), since the answer would
  cost more; not with `output_path`.
- `qwen_read_files` reads from any folder but refuses sensitive paths, and `output_path` refuses
  them as targets. The list: `~/.ssh`, `~/.gnupg`, `~/.aws`, `~/.config`, `~/.claude`,
  `~/.claude.json`, `~/.codex`, `~/.kube`, `~/.docker/config.json`, `~/.npmrc`, `~/.pypirc`,
  `~/.pgpass`, `~/.my.cnf`, `~/.vault-token`, `~/.bash_history`, `~/.zsh_history`,
  `~/.local/share/keyrings` and `~/.password-store`, with everything under them; the same names
  anywhere in a path (a `.ssh`, `.claude` or `.config` folder in any project or backup, a
  `.docker/config.json`); and any path component matching `.env*`, `.mcp.json`, `*.pem`, `*.key`,
  `*.tfstate`, `*.tfstate.backup`, `id_rsa*`, `id_dsa*`, `id_ecdsa*`, `id_ed25519*`, `.netrc`,
  `*credentials*` or `*secret*` (so a folder named `secrets` is refused with all it holds).
  Links are resolved first, and case is ignored. Folder walks skip `.git`, `node_modules`,
  `.venv`, `__pycache__`, `.qwen-local` and binary files.
- Files `qwen_read_files` could not read (sensitive, binary, a converter missing) are listed after
  the result, grouped by reason, with at most 10 example paths in all; the full list is in
  `runs.jsonl`.

### What it keeps on disk

A `.qwen-local/` folder in the folder the server runs in (in Claude Code, the folder you started
`claude` in, which is also where `qwen_run` runs commands by default):

- `out/<id>.log`: the full material of each call (cleaned output or converted text); the line
  numbers the model cites refer to it. Logs older than 7 days are removed when the server starts.
- `runs.jsonl`: one line per call: time, tool, the command (with its folder, time limit, exit
  code and duration) or the paths, size, parts, whether the model answered, notes, log path and
  output file. For `qwen_read_files`, also the files read (`files`), the files not read with the
  reason (`skipped`), and in `transformar` the files written (`written`), not written (`failed`)
  and left undone (`pending`).
- `.gitignore` containing `*`, so the folder stays out of `git status`.

### Prerequisites

| Program | Arch package | Debian/Ubuntu package | Used for | Level |
|---|---|---|---|---|
| `python3` | `python` | `python3` | the MCP server (standard library only) | required |
| model server | — | — | the local model: an OpenAI-compatible API at `QWEN_LOCAL_URL` (`llama-server`, 128K context) | required to delegate; without it, the plugin steps aside |
| `bash` | `bash` | `bash` | running `qwen_run` commands | required |
| `pdftotext` | `poppler` | `poppler-utils` | PDF → text | recommended |
| `pandoc` 2.15 or later | `pandoc-cli` | `pandoc` | `.docx`/`.odt`/`.epub`/`.html`/`.rst` → text | recommended |
| `man` | `man-db` | `man-db` | man pages through `qwen_run` | recommended |
| `tesseract` + languages | `tesseract` `tesseract-data-por` `tesseract-data-eng` | `tesseract-ocr` `tesseract-ocr-por` | scanned PDFs (slow) | optional |
| `rg`, `jq` | `ripgrep`, `jq` | `ripgrep`, `jq` | not used by the plugin; they help Claude narrow a command before delegating | suggested |

```
# Arch
sudo pacman -S --needed python bash poppler pandoc-cli man-db
sudo pacman -S --needed tesseract tesseract-data-por tesseract-data-eng   # optional
sudo pacman -S --needed ripgrep jq                                       # suggested

# Debian/Ubuntu
sudo apt-get install python3 bash poppler-utils pandoc man-db
sudo apt-get install tesseract-ocr tesseract-ocr-por   # optional
sudo apt-get install ripgrep jq                        # suggested
```

- **pandoc 2.15 or later.** pandoc runs with `--sandbox` (available from 2.15), so a document
  cannot pull in other files or URLs. With an older pandoc, or one whose version cannot be read,
  pandoc is not run: `.html` and `.rst` files are read as plain text, and `.docx`, `.odt` and
  `.epub` files are skipped. Check with `pandoc --version`; some distributions ship an older one
  (Ubuntu 22.04 and Debian 11 ship 2.9).
- A missing converter refuses only the files that need it, with the package to install; the other
  files are read. `qwen_status` reports the same table, with pandoc's `version` and whether it can
  run sandboxed (`sandbox`).
- The plugin does not start or manage the model server.

### Configuration

The server reads these environment variables. In Claude Code, export them before starting
`claude`, or put them in the `env` block of `~/.claude/settings.json`; the MCP server inherits
both.

| Variable | Default | Meaning |
|---|---|---|
| `QWEN_LOCAL_URL` | `http://127.0.0.1:8080` | base URL of the OpenAI-compatible server; a trailing `/v1` is removed |
| `QWEN_LOCAL_MODEL` | `qwen3.6` | model name sent with each request |
| `QWEN_LOCAL_RUNS` | `./.qwen-local` | folder for the logs and `runs.jsonl`; a relative path is taken from the server's folder |
| `QWEN_LOCAL_RAW_MAX` | `7000` | output of at most this many characters comes back as it is, without the model |
| `QWEN_LOCAL_CMD_TIMEOUT` | `600` | default time limit of a `qwen_run` command, in seconds; a call may ask for up to 3600 with `timeout_s` |
| `QWEN_LOCAL_MAX_PARTS` | `8` | most parts one call may be split into: parts of ~80K tokens (`qwen_run`, `consolidar`), or of ~40K tokens per file (`transformar`) |

**Time limits.** When a command runs out of time, its process group is ended and the output so
far is used (`exit=timeout`). The plugin's `.mcp.json` sets Claude Code's limit for an MCP tool
call to 6 hours (`"timeout": 21600000`, in milliseconds), because a long transformation can take
hours.

### Permissions

Claude Code asks before each call of an MCP tool. To stop the questions, add the tools to
`permissions.allow` in `~/.claude/settings.json` (every project) or in a project's
`.claude/settings.json`:

```json
{
  "permissions": {
    "allow": [
      "mcp__plugin_qwen-local_qwen-local__qwen_status",
      "mcp__plugin_qwen-local_qwen-local__qwen_read_files",
      "mcp__plugin_qwen-local_qwen-local__qwen_run"
    ]
  }
}
```

**Allowing `qwen_run` lets Claude run any command without asking you.** Claude Code approves an
MCP tool as a whole, without looking at the command, and the plugin does not filter commands.
Every call is recorded in `.qwen-local/runs.jsonl`. To keep approving commands one by one, leave
`qwen_run` out of the list. Allowing `qwen_read_files` or `qwen_run` also lets Claude have results
written to new files, or to existing ones with `overwrite`; sensitive paths are refused either way.

### Other agents

The same `server.py` works as an MCP server in Codex, opencode and Kilo. Their configuration is
outside the plugin, so you set it by hand; the snippets below set the same 6-hour limit for a
tool call as the plugin's `.mcp.json`.
Point them at a clone of this repository (`/path/to/claude-plugins` below): the copy Claude Code
installs lives in a cache folder whose name changes with each version. The skill is for Claude
Code only; in the other agents, the tool descriptions are what tells the model when to use the
tools.

#### Codex

`~/.codex/config.toml`:

```toml
[mcp_servers.qwen-local]
command = "python3"
args = ["/path/to/claude-plugins/qwen-local/mcp/server.py"]
tool_timeout_sec = 21600
```

- `tool_timeout_sec` is how long a tool call may run, in seconds (Codex's default is 60). Checked
  with codex-cli 0.172.0: `codex mcp get qwen-local --json` reads it as `21600`.
- Environment variables go in a `[mcp_servers.qwen-local.env]` table.
- **Not confirmed:** Codex's documentation does not say which folder the server starts in when
  this table sets no `cwd`. That folder is where `qwen_run` runs commands by default, where
  relative paths are taken from, and where `.qwen-local/` is created. Check it with a `qwen_run`
  of `pwd`; if it is not the project, give each `qwen_run` call its `cwd` argument (the folder to
  run the command in) and use absolute `paths` and `output_path`.

#### opencode

`opencode.json` (or `opencode.jsonc`) in `~/.config/opencode/` (every project) or in the project:

```json
{
  "$schema": "https://opencode.ai/config.json",
  "mcp": {
    "servers": {
      "qwen-local": {
        "type": "local",
        "command": ["python3", "/path/to/claude-plugins/qwen-local/mcp/server.py"],
        "timeout": { "execution": 21600000 }
      }
    }
  }
}
```

- `timeout.execution` covers tool calls, in milliseconds (opencode's documented default is 12
  hours). Checked with opencode 2.4.3: the entry is accepted and `opencode mcp list` shows the
  server connected. **Not confirmed:** that a tool call honors `execution`; no tool call was run
  through opencode.
- This is the format of opencode 2 (`mcp.servers`). opencode 2.4.3 does not load a server placed
  directly under `mcp` (the older format).
- Environment variables go in `environment`, next to `command`. A local server starts in the
  project folder, per opencode's documentation.

#### Kilo

`~/.config/kilo/kilo.jsonc` (every project), or `kilo.jsonc` or `.kilo/kilo.jsonc` in the project:

```jsonc
{
  "mcp": {
    "qwen-local": {
      "type": "local",
      "command": ["python3", "/path/to/claude-plugins/qwen-local/mcp/server.py"],
      "enabled": true,
      "timeout": 21600000
    }
  }
}
```

- `timeout` is in milliseconds (Kilo's documented default for a local server is 10 seconds).
  Checked with the Kilo CLI 7.8.40: it limits tool calls (with `3000`, a `qwen_run` of `sleep 8`
  failed after 3 s with "Request timed out"), `21600000` is accepted, and the server starts in the
  project folder. The Kilo editor extensions were not tested.
- Environment variables go in `environment`. Kilo names MCP tools `<server>_<tool>` in its
  approval rules: `"permission": { "qwen-local_*": "allow" }` allows all three (see
  [Permissions](#permissions) for what that means for `qwen_run`).

### Limits

- **Speed.** On the reference setup, the model reads roughly 500–600 tokens/s (~2.5 minutes per
  80K tokens) and generates ~25–35 tokens/s (~1,500–2,000 tokens per minute). Translating a
  30K-token document takes ~15–20 minutes. Split big jobs into several calls.
- **`CLAUDE_ENV_FILE`.** Variables that other plugins inject into Claude's Bash through
  session-start hooks (`CLAUDE_ENV_FILE`) do not reach `qwen_run`. `qwen_run` starts a fresh bash
  with your `~/.bashrc`: put venv activation and `export`s in the command line itself.
- **`~/.bashrc` side effects.** `qwen_run` loads your `~/.bashrc` (in an interactive bash) on
  every call. A `.bashrc` that `exec`s another shell or tmux replaces bash before the command
  runs, so `qwen_run` runs nothing; anything `.bashrc` prints to standard output lands at the
  start of every output. Guard such lines with `[ -t 1 ]` (true only in a terminal; `qwen_run`'s
  output is a pipe).
- **No sensitive-path barrier in `qwen_run`.** `qwen_read_files` refuses sensitive paths;
  `qwen_run` runs any command, and its output goes to the log and to the model.
- **Detached processes.** On a timeout or a cancellation, the command's process group is ended. A
  process that detached itself with `setsid` is no longer in that group and keeps running.
- **Relative `output_path`.** A relative `output_path` (like relative `paths`) is taken from the
  server's folder (in Claude Code, the folder you started `claude` in), not from `qwen_run`'s
  `cwd`. With `cwd`, pass an absolute `output_path`.
- **Output dense in digits.** The model takes each digit as a token, so long lists of numbers,
  timestamps or hashes hold far more tokens than prose of the same length, and the `tokens~`
  estimate in the header understates them (a `too-large` message gives the count measured with
  the server's tokenizer, when it offers `/tokenize`). For example, `seq 1 20000` (~109K
  characters, `tokens~=31112`) comes to ~258K tokens with its lines numbered: it was read in 4
  parts and took ~8.5 minutes. Narrow such output (`grep`, `tail`) before delegating when you
  can.
- **Very large material.** Material that needs more than 8 parts gets no answer: about 576K tokens
  as the server counts them (8 parts of 80K tokens, filled to 90%), which is roughly 2 MB of
  prose but only ~0.6 MB of output dense in digits; in `transformar`, half that per file.
  Material over 2,560,000 characters is refused before it is read. Command output beyond 64 MiB
  is cut (`note=output-truncated-64MiB`).
- **An agent running on the same local model.** Sessions whose main agent runs on this same model
  server are not handled. The server has a single slot, so each delegation would evict the
  agent's own conversation from the model's cache.

---

<a name="portugues"></a>

## Português

O `qwen-local` deixa o Claude passar leituras longas para um modelo local, para gastar menos do
seu limite de uso do Claude. O Claude roda um comando, ou aponta arquivos, e recebe só a resposta
do modelo local ao que perguntou, mais o caminho do material completo. Resultados longos (um
resumo, uma tradução) podem ir direto para um arquivo. O texto em si nunca passa pelo Claude: as
ferramentas recebem **comandos e caminhos, nunca conteúdo**.

O plugin traz um servidor MCP (`qwen-local/mcp/server.py`, só com a biblioteca padrão do Python) e
uma skill que diz ao Claude quando delegar. O modelo local é o servidor compatível com a API da
OpenAI que responde em `QWEN_LOCAL_URL` (por padrão, um `llama-server` em `http://127.0.0.1:8080`
com contexto de 128K tokens). Quando ele não responde, as ferramentas saem do caminho e o Claude
trabalha como se o plugin não estivesse instalado.

> A instalação fica no [README](../README.md) (`/plugin install qwen-local@ditoro-plugins`).

### As ferramentas

| Ferramenta | O que faz |
|---|---|
| `qwen_run(command, instruction, cwd?, timeout_s?, think?, output_path?, overwrite?)` | Roda uma linha de comando no bash (com o seu `~/.bashrc`, stdin vindo de `/dev/null`, stdout e stderr num só fluxo), guarda a saída limpa num log e devolve a resposta do modelo à `instruction` sobre ela. Saídas de até 7000 caracteres voltam como estão, sem passar pelo modelo (salvo com `output_path`). |
| `qwen_read_files(paths, instruction, think?, output_path?, mode?, overwrite?)` | Lê arquivos, pastas e curingas (texto, Markdown, LaTeX, logs, código, `.gz`/`.xz`/`.bz2`, PDF, `.docx`/`.odt`/`.epub`/`.html`/`.rst`) e devolve a resposta do modelo. `mode="transformar"` reescreve o material pedaço por pedaço (traduzir, reformatar) em `output_path`, um arquivo de saída por arquivo de entrada. |
| `qwen_status()` | Se o servidor do modelo responde, o modelo e o tamanho do contexto, e quais conversores estão instalados ou faltando, com o pacote que fornece cada um. |

- Todo resultado começa com um cabeçalho `[qwen-local]` de pares `chave=valor`; chaves sem valor
  ficam de fora. O `qwen_run` traz `exit` (o código de saída, `timeout` ou `cancelled`; morte pelo
  sinal n vira 128+n), `source`, `log`, `lines`, `chars`, `tokens~`, `parts`, `written` e `note`.
  O `qwen_read_files` traz as mesmas sem `exit`, e com `files` (quantos arquivos foram lidos)
  depois de `log`. `source` é `local-model`, `raw` ou `none`; `log` é o caminho do material
  completo; `tokens~` é uma estimativa rápida de 3,5 caracteres por token. No modo padrão
  (`consolidar`), o modelo cita as linhas de onde tirou a resposta (`L123: …`), e uma segunda
  linha pede ao Claude que as confira no log antes de agir; no `transformar`, cuja saída não cita
  linhas, ela pede que o Claude confira por amostragem trechos dos arquivos gravados.
- `output_path` grava o resultado num arquivo em vez de devolvê-lo; voltam só o tamanho e uma
  amostra de ~300 caracteres. Arquivo já existente é recusado, salvo com `overwrite`; pastas no
  caminho são criadas; destinos sensíveis são sempre recusados, assim como um destino que seja um
  dos arquivos lidos, mesmo com `overwrite`. No `transformar`, a varredura de pastas e os curingas
  deixam de fora a pasta de saída, para que repetir a chamada numa pasta dentro da entrada não leia
  a saída anterior.
- Material grande demais para um pedido é lido em partes de ~80K tokens (~40K em `transformar`),
  com a mesma instrução, e as respostas parciais são juntadas num pedido final. O tamanho das
  partes usa a contagem de tokens do próprio servidor do modelo quando ele oferece
  `POST /tokenize` (o llama-server oferece; material acima de 1 MB é medido em três amostras de
  200 000 caracteres, espaçadas por igual), com 10% de folga; senão, usa a estimativa de 3,5
  caracteres por token. Uma parte que o servidor ainda recusa por não caber no contexto é dividida
  em duas e enviada de novo. Material que precisa de mais de 8 partes (`QWEN_LOCAL_MAX_PARTS`),
  contando essas divisões, fica sem resposta (`note=too-large`): o resultado traz a contagem de
  tokens, medida do mesmo jeito, e sugere estreitar o comando ou apontar menos arquivos.
- Material muito além disso é recusado antes de ser lido, copiado ou medido (`note=too-large`):
  tudo o que passa de 4 caracteres por token dessas partes, 2 560 000 caracteres com 8 partes. O
  `qwen_read_files` soma o tamanho em disco dos arquivos lidos como texto puro antes de ler
  qualquer um, para de descompactar um `.gz`/`.xz`/`.bz2` nesse limite e para assim que o texto
  convertido de PDFs e documentos passa dele; a conta vale para todos os arquivos de uma chamada,
  também no `transformar`, e nada é salvo em log. O `qwen_run` recusa a saída acima dele antes de
  numerá-la; a saída fica no log.
- Quando o modelo está fora do ar, ou falha no meio, não há resposta parcial e nada parcial é
  gravado: o `qwen_run` devolve a saída como o Bash devolveria (inteira até ~30 000 caracteres;
  acima disso, os primeiros 2 000 e o caminho do log), e o `qwen_read_files` lista os arquivos
  para o Claude lê-los normalmente (no máximo 50; a lista completa fica no `runs.jsonl`). No
  `transformar` com vários arquivos de entrada, uma falha do modelo, ou um arquivo que se revela
  grande demais no meio do caminho (`note=too-large`), interrompe a execução: os arquivos
  terminados antes continuam gravados, e os demais aparecem como "Not written".
- Quando o modelo está no ar mas responde vazio (em geral porque, com `think`, o raciocínio gastou
  todo o limite de saída), o resultado é o mesmo de quando ele está fora do ar, com
  `note=local-model-empty-reply`, mas diz que o plugin continua utilizável: tente de novo com
  `think=false` ou com um pedido mais estreito. Com `think`, cada pedido ganha 8 192 tokens de
  saída a mais para o raciocínio.
- Quando a saída do `qwen_run` tem até ~30 000 caracteres e a resposta do modelo não é mais curta
  que ela, a saída volta como está (`source=raw`, `note=answer-not-shorter`), já que a resposta
  custaria mais; não vale com `output_path`.
- O `qwen_read_files` lê de qualquer pasta, mas recusa caminhos sensíveis, e o `output_path` os
  recusa como destino. A lista: `~/.ssh`, `~/.gnupg`, `~/.aws`, `~/.config`, `~/.claude`,
  `~/.claude.json`, `~/.codex`, `~/.kube`, `~/.docker/config.json`, `~/.npmrc`, `~/.pypirc`,
  `~/.pgpass`, `~/.my.cnf`, `~/.vault-token`, `~/.bash_history`, `~/.zsh_history`,
  `~/.local/share/keyrings` e `~/.password-store`, com tudo o que há dentro deles; os mesmos nomes
  em qualquer ponto de um caminho (uma pasta `.ssh`, `.claude` ou `.config` em qualquer projeto
  ou backup, um `.docker/config.json`); e qualquer componente do caminho que case com `.env*`,
  `.mcp.json`, `*.pem`, `*.key`, `*.tfstate`, `*.tfstate.backup`, `id_rsa*`, `id_dsa*`,
  `id_ecdsa*`, `id_ed25519*`, `.netrc`, `*credentials*` ou `*secret*` (então uma pasta chamada
  `secrets` é recusada com tudo o que contém). Links são resolvidos antes, e maiúsculas e
  minúsculas não fazem diferença. Na varredura de pastas, pula `.git`, `node_modules`, `.venv`,
  `__pycache__`, `.qwen-local` e arquivos binários.
- Os arquivos que o `qwen_read_files` não conseguiu ler (sensíveis, binários, conversor ausente)
  aparecem depois do resultado, agrupados por motivo, com no máximo 10 caminhos de exemplo ao
  todo; a lista completa fica no `runs.jsonl`.

### O que fica no disco

Uma pasta `.qwen-local/` na pasta em que o servidor roda (no Claude Code, a pasta em que você
iniciou o `claude`, que é também onde o `qwen_run` roda os comandos por padrão):

- `out/<id>.log`: o material completo de cada chamada (saída limpa ou texto convertido); os
  números de linha citados pelo modelo se referem a ele. Logs com mais de 7 dias são apagados
  quando o servidor inicia.
- `runs.jsonl`: uma linha por chamada: hora, ferramenta, o comando (com pasta, tempo limite,
  código de saída e duração) ou os caminhos, tamanho, partes, se o modelo respondeu, observações,
  caminho do log e arquivo de saída. No `qwen_read_files`, também os arquivos lidos (`files`), os
  não lidos com o motivo (`skipped`) e, no `transformar`, os arquivos gravados (`written`), os não
  gravados (`failed`) e os que ficaram por fazer (`pending`).
- `.gitignore` com `*`, para a pasta não aparecer no `git status`.

### Pré-requisitos

| Programa | Pacote no Arch | Pacote no Debian/Ubuntu | Para quê | Nível |
|---|---|---|---|---|
| `python3` | `python` | `python3` | o servidor MCP (só a biblioteca padrão) | obrigatório |
| servidor do modelo | — | — | o modelo local: uma API compatível com a da OpenAI em `QWEN_LOCAL_URL` (`llama-server`, contexto de 128K) | obrigatório para delegar; sem ele, o plugin sai do caminho |
| `bash` | `bash` | `bash` | executar os comandos do `qwen_run` | obrigatório |
| `pdftotext` | `poppler` | `poppler-utils` | PDF → texto | recomendado |
| `pandoc` 2.15 ou mais novo | `pandoc-cli` | `pandoc` | `.docx`/`.odt`/`.epub`/`.html`/`.rst` → texto | recomendado |
| `man` | `man-db` | `man-db` | man pages pelo `qwen_run` | recomendado |
| `tesseract` + idiomas | `tesseract` `tesseract-data-por` `tesseract-data-eng` | `tesseract-ocr` `tesseract-ocr-por` | PDF escaneado (lento) | opcional |
| `rg`, `jq` | `ripgrep`, `jq` | `ripgrep`, `jq` | não são usados pelo plugin; ajudam o Claude a estreitar um comando antes de delegar | sugerido |

```
# Arch
sudo pacman -S --needed python bash poppler pandoc-cli man-db
sudo pacman -S --needed tesseract tesseract-data-por tesseract-data-eng   # opcional
sudo pacman -S --needed ripgrep jq                                       # sugerido

# Debian/Ubuntu
sudo apt-get install python3 bash poppler-utils pandoc man-db
sudo apt-get install tesseract-ocr tesseract-ocr-por   # opcional
sudo apt-get install ripgrep jq                        # sugerido
```

- **pandoc 2.15 ou mais novo.** O pandoc roda com `--sandbox` (disponível a partir da 2.15), para
  que um documento não puxe outros arquivos nem URLs. Com um pandoc mais antigo, ou cuja versão não
  dá para ler, o pandoc não é executado: arquivos `.html` e `.rst` são lidos como texto puro, e
  `.docx`, `.odt` e `.epub` são pulados. Confira com `pandoc --version`; algumas distribuições
  trazem um mais antigo (o Ubuntu 22.04 e o Debian 11 trazem o 2.9).
- Um conversor ausente recusa só os arquivos que dependem dele, com o pacote a instalar; os outros
  arquivos são lidos. O `qwen_status` mostra o mesmo quadro, com a versão do pandoc (`version`) e
  se ele pode rodar com sandbox (`sandbox`).
- O plugin não sobe nem gerencia o servidor do modelo.

### Configuração

O servidor lê estas variáveis de ambiente. No Claude Code, exporte-as antes de iniciar o `claude`,
ou coloque-as no bloco `env` do `~/.claude/settings.json`; o servidor MCP herda as duas formas.

| Variável | Padrão | Significado |
|---|---|---|
| `QWEN_LOCAL_URL` | `http://127.0.0.1:8080` | URL base do servidor compatível com a API da OpenAI; um `/v1` no fim é removido |
| `QWEN_LOCAL_MODEL` | `qwen3.6` | nome do modelo enviado em cada pedido |
| `QWEN_LOCAL_RUNS` | `./.qwen-local` | pasta dos logs e do `runs.jsonl`; um caminho relativo parte da pasta do servidor |
| `QWEN_LOCAL_RAW_MAX` | `7000` | saídas de até esse número de caracteres voltam como estão, sem o modelo |
| `QWEN_LOCAL_CMD_TIMEOUT` | `600` | tempo limite padrão de um comando do `qwen_run`, em segundos; uma chamada pode pedir até 3600 com `timeout_s` |
| `QWEN_LOCAL_MAX_PARTS` | `8` | máximo de partes em que uma chamada pode ser dividida: partes de ~80K tokens (`qwen_run`, `consolidar`), ou de ~40K tokens por arquivo (`transformar`) |

**Tempos limite.** Quando o tempo de um comando acaba, o grupo de processos dele é encerrado e o
que saiu até ali é usado (`exit=timeout`). O `.mcp.json` do plugin fixa em 6 horas o limite do
Claude Code para uma chamada de ferramenta MCP (`"timeout": 21600000`, em milissegundos), porque
uma transformação longa pode levar horas.

### Permissões

O Claude Code pergunta antes de cada chamada de ferramenta MCP. Para não haver pergunta, inclua as
ferramentas em `permissions.allow` no `~/.claude/settings.json` (todos os projetos) ou no
`.claude/settings.json` de um projeto:

```json
{
  "permissions": {
    "allow": [
      "mcp__plugin_qwen-local_qwen-local__qwen_status",
      "mcp__plugin_qwen-local_qwen-local__qwen_read_files",
      "mcp__plugin_qwen-local_qwen-local__qwen_run"
    ]
  }
}
```

**Liberar o `qwen_run` deixa o Claude rodar qualquer comando sem perguntar a você.** O Claude Code
libera uma ferramenta MCP por inteiro, sem olhar o comando, e o plugin não filtra comandos. Cada
chamada fica registrada em `.qwen-local/runs.jsonl`. Para continuar aprovando os comandos um a um,
deixe o `qwen_run` fora da lista. Liberar o `qwen_read_files` ou o `qwen_run` também deixa o
Claude mandar gravar resultados em arquivos novos, ou em existentes com `overwrite`; caminhos
sensíveis são recusados de qualquer forma.

### Outros agentes

O mesmo `server.py` funciona como servidor MCP no Codex, no opencode e no Kilo. A configuração
deles fica fora do plugin, então é feita à mão; os trechos abaixo fixam para uma chamada de
ferramenta o mesmo limite de 6 horas do `.mcp.json` do plugin.
Aponte para um clone deste repositório (`/path/to/claude-plugins` abaixo): a cópia que o Claude
Code instala fica numa pasta de cache cujo nome muda a cada versão. A skill é só do Claude Code;
nos outros agentes, são as descrições das ferramentas que dizem ao modelo quando usá-las.

#### Codex

`~/.codex/config.toml`:

```toml
[mcp_servers.qwen-local]
command = "python3"
args = ["/path/to/claude-plugins/qwen-local/mcp/server.py"]
tool_timeout_sec = 21600
```

- `tool_timeout_sec` é quanto tempo uma chamada de ferramenta pode durar, em segundos (o padrão do
  Codex é 60). Conferido com o codex-cli 0.172.0: `codex mcp get qwen-local --json` lê `21600`.
- Variáveis de ambiente vão numa tabela `[mcp_servers.qwen-local.env]`.
- **Não confirmado:** a documentação do Codex não diz em que pasta o servidor inicia quando essa
  tabela não define `cwd`. É nessa pasta que o `qwen_run` roda os comandos por padrão, de onde
  partem os caminhos relativos e onde a `.qwen-local/` é criada. Confira com um `qwen_run` de
  `pwd`; se não for o projeto, passe a cada chamada do `qwen_run` o argumento `cwd` (a pasta em que
  o comando roda) e use `paths` e `output_path` absolutos.

#### opencode

`opencode.json` (ou `opencode.jsonc`) em `~/.config/opencode/` (todos os projetos) ou no projeto:

```json
{
  "$schema": "https://opencode.ai/config.json",
  "mcp": {
    "servers": {
      "qwen-local": {
        "type": "local",
        "command": ["python3", "/path/to/claude-plugins/qwen-local/mcp/server.py"],
        "timeout": { "execution": 21600000 }
      }
    }
  }
}
```

- `timeout.execution` vale para as chamadas de ferramenta, em milissegundos (o padrão documentado
  do opencode é 12 horas). Conferido com o opencode 2.4.3: a entrada é aceita e o
  `opencode mcp list` mostra o servidor conectado. **Não confirmado:** que uma chamada de
  ferramenta respeite o `execution`; nenhuma chamada foi feita pelo opencode.
- Este é o formato do opencode 2 (`mcp.servers`). O opencode 2.4.3 não carrega um servidor posto
  direto sob `mcp` (o formato antigo).
- Variáveis de ambiente vão em `environment`, ao lado de `command`. Um servidor local inicia na
  pasta do projeto, segundo a documentação do opencode.

#### Kilo

`~/.config/kilo/kilo.jsonc` (todos os projetos), ou `kilo.jsonc` ou `.kilo/kilo.jsonc` no projeto:

```jsonc
{
  "mcp": {
    "qwen-local": {
      "type": "local",
      "command": ["python3", "/path/to/claude-plugins/qwen-local/mcp/server.py"],
      "enabled": true,
      "timeout": 21600000
    }
  }
}
```

- `timeout` é em milissegundos (o padrão documentado do Kilo para servidor local é 10 segundos).
  Conferido com o Kilo CLI 7.8.40: ele limita as chamadas de ferramenta (com `3000`, um `qwen_run`
  de `sleep 8` falhou depois de 3 s com "Request timed out"), `21600000` é aceito, e o servidor
  inicia na pasta do projeto. As extensões de editor do Kilo não foram testadas.
- Variáveis de ambiente vão em `environment`. Nas regras de aprovação, o Kilo chama as ferramentas
  MCP de `<servidor>_<ferramenta>`: `"permission": { "qwen-local_*": "allow" }` libera as três
  (veja em [Permissões](#permissões) o que isso significa para o `qwen_run`).

### Limites

- **Velocidade.** Na configuração de referência, o modelo lê cerca de 500–600 tokens/s (~2,5
  minutos a cada 80K tokens) e gera ~25–35 tokens/s (~1 500–2 000 tokens por minuto). Traduzir um
  documento de 30K tokens leva ~15–20 minutos. Divida trabalhos grandes em várias chamadas.
- **`CLAUDE_ENV_FILE`.** Variáveis que outros plugins injetam no Bash do Claude por ganchos de
  início de sessão (`CLAUDE_ENV_FILE`) não chegam ao `qwen_run`. O `qwen_run` inicia um bash novo
  com o seu `~/.bashrc`: ponha a ativação do venv e os `export` na própria linha do comando.
- **Efeitos do `~/.bashrc`.** O `qwen_run` carrega o seu `~/.bashrc` (num bash interativo) a cada
  chamada. Um `.bashrc` que dá `exec` em outro shell ou no tmux substitui o bash antes de o comando
  rodar, e o `qwen_run` não roda nada; tudo o que o `.bashrc` imprime na saída padrão aparece no
  começo de toda saída. Proteja essas linhas com `[ -t 1 ]` (verdadeiro só num terminal; a saída
  do `qwen_run` é um pipe).
- **Sem barreira de caminhos sensíveis no `qwen_run`.** O `qwen_read_files` recusa caminhos
  sensíveis; o `qwen_run` roda qualquer comando, e a saída vai para o log e para o modelo.
- **Processos desligados do grupo.** Quando o tempo acaba ou a chamada é cancelada, o grupo de
  processos do comando é encerrado. Um processo que se desligou com `setsid` não está mais nesse
  grupo e continua rodando.
- **`output_path` relativo.** Um `output_path` relativo (como os `paths` relativos) parte da pasta
  do servidor (no Claude Code, a pasta em que você iniciou o `claude`), não do `cwd` do `qwen_run`.
  Com `cwd`, passe um `output_path` absoluto.
- **Saída cheia de dígitos.** O modelo trata cada dígito como um token, então listas longas de
  números, carimbos de hora ou hashes têm bem mais tokens que um texto corrido do mesmo tamanho, e
  a estimativa `tokens~` do cabeçalho fica abaixo do real (uma mensagem de `too-large` traz a
  contagem medida com o tokenizador do servidor, quando ele oferece `/tokenize`). Por exemplo,
  `seq 1 20000` (~109K caracteres, `tokens~=31112`) chega a ~258K tokens com as linhas numeradas:
  foi lido em 4 partes e levou ~8,5 minutos. Estreite esse tipo de saída (`grep`, `tail`) antes de
  delegar, quando der.
- **Material muito grande.** Material que precisa de mais de 8 partes fica sem resposta: cerca de
  576K tokens na contagem do servidor (8 partes de 80K tokens, preenchidas até 90%), o que dá uns
  2 MB de texto corrido, mas só ~0,6 MB de saída cheia de dígitos; no `transformar`, metade disso
  por arquivo. Material acima de 2 560 000 caracteres é recusado antes de ser lido. Saída de
  comando acima de 64 MiB é cortada (`note=output-truncated-64MiB`).
- **Agente rodando no mesmo modelo local.** Sessões cujo agente principal roda no mesmo servidor
  do modelo não são tratadas. O servidor tem um slot só, então cada delegação tiraria do cache do
  modelo a conversa do próprio agente.

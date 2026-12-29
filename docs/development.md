# Development guide

This repository **is** a Claude Code plugin marketplace (`ditoro-plugins`): a catalog of plugins,
each shipping one or more skills. There is no build step — the "code" is mostly Markdown skills plus
JSON manifests that Claude Code reads. A plugin may also ship Python code with its own tests
(the helper scripts of `revisor-academico` and `project-documenter`, and `qwen-local`'s MCP server; see
[Skills with scripts](#skills-with-scripts)).

## Repository structure

```
claude-plugins/                          # the repo IS the marketplace
├── .claude-plugin/marketplace.json      # catalog of plugins (marketplace version)
├── README.md                            # user-facing, bilingual (EN + PT-BR)
├── CLAUDE.md                            # AI-agent guidance (essentials + links here)
├── docs/
│   ├── development.md                   # this file
│   └── <plugin>.md                      # per-plugin deep dive
└── <plugin>/                            # one folder per plugin
    ├── .claude-plugin/plugin.json       # plugin version
    └── skills/<skill>/
        ├── SKILL.md                     # skill version (metadata.version)
        ├── CHANGELOG.md                 # per-skill history
        ├── references/                  # optional: docs the skill loads on demand
        └── scripts/                     # optional: helper scripts + their test_*.py
```

## Versioning: three independent layers

| Layer       | File                                  | Field                            | Versions          |
|-------------|---------------------------------------|----------------------------------|-------------------|
| Marketplace | `.claude-plugin/marketplace.json`     | `metadata.version`               | the catalog       |
| Plugin      | `<plugin>/.claude-plugin/plugin.json` | `version`                        | the package       |
| Skill       | `<plugin>/skills/<skill>/SKILL.md`    | `metadata.version` (frontmatter) | the skill content |

Plugin and skill move together (same number). The marketplace version moves **only** when the
catalog changes (a plugin is added or removed). Per-skill history lives in a sibling `CHANGELOG.md`,
kept out of `SKILL.md` so the skill body stays lean and isn't loaded into context.

A skill's frontmatter requires only `name` and `description`; everything under `metadata`
(`version`, `updated`) is a free-form convention this repo adopts, not part of the skill spec.

## Releasing a change to a skill

1. `SKILL.md` — bump `metadata.version` and update `metadata.updated`.
2. `<plugin>/.claude-plugin/plugin.json` — bump `version` to the **same** number.
3. `<plugin>/skills/<skill>/CHANGELOG.md` — add a new entry at the top.
4. `README.md` — update the version in the plugins table (**both** language sections).
5. Commit and push. Installed copies update via `/plugin marketplace update ditoro-plugins`.

**On every PR merged into `main` and every direct commit to `main`**, review the plugin's
`description` in **both** `<plugin>/.claude-plugin/plugin.json` and its `plugins[]` entry in
`marketplace.json`, and update them if they no longer match what the skill does. Nothing else in
the release steps touches `marketplace.json`, so without this check its description freezes at the
day the plugin was added.

Bump the marketplace `metadata.version` **only** when adding or removing a plugin from the catalog;
a description update alone does not bump it.

## Testing a plugin locally

Point a marketplace at your local clone instead of GitHub (replace the placeholder with the
absolute path of your checkout):

```
/plugin marketplace add /path/to/your/claude-plugins-checkout
/plugin install <plugin>@ditoro-plugins
```

## Adding a new plugin

1. Create `<plugin>/.claude-plugin/plugin.json` and `<plugin>/skills/<skill>/SKILL.md`
   (+ `CHANGELOG.md`), mirroring an existing plugin.
2. Add an entry to `marketplace.json` `plugins[]` (`"source": "./<plugin>"`) and bump the
   marketplace `metadata.version`.
3. Add a row to the README plugins table (**both** language sections), linking to `docs/<plugin>.md`.
4. Write `docs/<plugin>.md`.

## Skills with scripts

`revisor-academico` runs a deterministic pre-pass (its "Fase 0") through Python scripts in
`skills/revisor-academico/scripts/`. They use only the standard library; at runtime they also need
`hunspell` with the `pt_BR` dictionary (e.g. `sudo apt-get install hunspell hunspell-pt-br`).
Tests are `unittest` modules (`test_*.py`) next to the scripts, with fixtures under `tests/`:

```
cd revisor-academico/skills/revisor-academico/scripts
python3 -m unittest discover -p 'test_*.py'
```

The spell-check tests fail if the `pt_BR` dictionary is not installed. `__pycache__/` is
git-ignored.

`qwen-local` ships an MCP server in `qwen-local/mcp/` (standard library only), declared in the
plugin's `.mcp.json`. Its tests are `unittest` modules under `mcp/tests/`:

```
cd qwen-local/mcp
python3 -m unittest discover -s tests -p 'test_*.py'
```

Tests that need `pdftotext` or `pandoc` are skipped when it is not installed, and
`test_integration.py`, which runs against the real model server, is skipped when nothing answers
on `QWEN_LOCAL_URL`.

`project-documenter` ships Python (standard library only) and Bash scripts, with `unittest` modules
next to them and fixtures under `tests/`:

```
cd project-documenter/skills/project-documenter/scripts
python3 -m unittest
```

They need Graphviz and Poppler. The tests that compile PDFs are skipped without a LaTeX engine, and the
ones that export draw.io diagrams are skipped without Chrome or access to `viewer.diagrams.net`.

## Conventions

- **Skill language behavior:** a skill's commit messages stay in **English**; what a skill says to
  the user follows the **user's conversation language**. Do not hard-code a single user-facing
  language. (See `commit-helper`.)
- **Repo docs language:** `README.md` is **bilingual** (English first, then Português); this dev
  guide is **English**; per-plugin docs are **bilingual by default**. Exception: a skill whose
  subject is intrinsically a single language may be documented in that language — e.g.
  `desrobotizar` and `revisor-academico` are **pt-BR only**.
- **Commits:** Conventional Commits v1.0.0 (this repo dogfoods `commit-helper`); commit messages in
  English.
- **Skill quality bar:** skills are reviewed against the `superpowers:writing-skills` skill.
  Behavioral or discovery changes warrant its subagent pressure/discovery test; bookkeeping changes
  (version metadata, examples) do not.
- **Skill `description`:** the frontmatter `description` states **when to use** the skill (triggers
  and symptoms), not a catalogue of what it does — keep it lean for discovery.

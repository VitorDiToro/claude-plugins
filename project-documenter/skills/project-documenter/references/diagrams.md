# Diagrams and images

Make a diagram when the reader needs to see a structure, a flow or an order. Each diagram answers one question, and its caption says which. Use 15 boxes at most. For more, make one diagram for the whole and one for each part.

| For | Use |
|---|---|
| Architecture, components, integration, flows, states | Graphviz: `diagrams/NAME.dot` |
| Messages in order between parts | LaTeX: the `sequence` environment. Markdown: a `mermaid` block |
| Any of these, when the user asks for draw.io or editable diagrams | `diagrams/NAME.drawio` |

`build.sh` exports `.dot` and `.drawio` files. Do not export them yourself. A box or an arrow exists only if the code has it. In a call diagram, the arrow goes from the caller to the callee.

## Graphviz

```dot
digraph loading {
  graph [rankdir=LR, nodesep=0.35, ranksep=0.6, fontname="Helvetica", fontsize=10];
  node  [shape=box, style="rounded,filled", fillcolor="#dae8fc", color="#6c8ebf", fontname="Helvetica", fontsize=10];
  edge  [color="#5f6b7a", fontname="Helvetica", fontsize=9];
  subgraph cluster_app { label="Application"; labeljust=l; color="#b0b8c4"; loader; parser; }
  files [shape=cylinder, label="backlog/*.md", fillcolor="#fff2cc", color="#d6b656"];
  loader -> parser [label="parse_task()"];
  parser -> files  [label="reads"];
}
```

Colors have a meaning, the same in the whole document: blue `#dae8fc`/`#6c8ebf` for parts of the project, yellow `#fff2cc`/`#d6b656` for data, grey `#f5f5f5`/`#666666` for external systems, red `#f8cecc`/`#b85450` for failure. The page is portrait: a chain of more than 6 boxes uses `rankdir=TB`.

## Sequence in LaTeX

```latex
\begin{sequence}{What happens when a file changes}
  \participant{app}{Application}
  \participant{loader}{Loader}
  \selfmsg{app}{check every 2 s}
  \msg{app}{loader}{load\_backlog()}
  \reply{loader}{app}{Backlog}
\end{sequence}
```

Five participants at most. A label has 4 words or less.

## draw.io

Write the `.dot` file, then convert it. The converter keeps the positions that Graphviz calculates, so that boxes do not overlap:

```bash
python3 SKILL/scripts/dot2drawio.py DOC/diagrams/NAME.dot DOC/diagrams/NAME.drawio
```

- The `.drawio` file is then the source of the diagram. Keep both files: the `.dot` is used if draw.io files cannot be exported.
- The converter supports the shapes box, ellipse, circle, diamond, cylinder, note and plaintext, and clusters. It does not support `record` shapes, HTML labels, `headlabel`, `taillabel` and `xlabel`.
- For a sequence diagram, copy `SKILL/assets/sequence.drawio` and edit its XML. The centers of the participants are 260 apart. Message `n` is at `y = 90 + 50n`. The height of a lifeline is `50 * (messages + 1) + 60`. Replies are dashed.
- If `build.sh` prints `drawio-fallback`, tell the user that the document shows the Graphviz version, and that the `.drawio` file is ready.
- To make an existing diagram editable, convert its `.dot`, then `record --rewritten`.

## Screenshots

Only when the user asks for them.

1. If the user gives an address where the project runs, use it, and go to step 4.
2. Prepare the command that runs the project with example data, not real data. A script of yours that loads the code of the project is also such a command.
3. Run it in a tool call that does nothing else, with the description "Run the project to make the screenshot". The user sees the command and this description before the code runs.
4. For a web page: `google-chrome --headless=new --window-size=1280,800 --screenshot=FILE URL`. For a terminal or desktop application, use the capture function of the project or of its framework. If there is none, ask the user for the image.
5. Look at the whole image for private data before you use it.
6. Save it in `DOC/images/` and pass it to `record --screenshots images/NAME.png`.
7. Stop only what you started. Your final message has the command that made the screenshot.

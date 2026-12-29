# Writing style and vocabulary

The text follows the structure rules of ASD-STE100 (Simplified Technical English). It does not use the closed dictionary of the standard. In other languages, use the same rules with the grammar of the language.

| Rule | Limit |
|---|---|
| Length of an instruction | 20 words |
| Length of a description | 25 words |
| Paragraph | One subject, 6 sentences at most |
| Voice and tense | Active voice, simple tenses |
| Instruction | One action in each sentence, in the imperative |
| Term | One name for each concept, the same one in text, tables and diagrams |
| Nouns in sequence | 3 at most. In Portuguese, no long chains of "de" |
| Sequences and conditions | A list |
| Warning | Before the step that it is about |

`check_section.py` measures the length of the sentences.

**Before:** After the configuration file has been loaded by the application, which happens at startup, the validation of the user session token expiration time is performed, and if it fails an error is returned.

**After:** The application loads the configuration file when it starts. Then it checks when the session token expires. If the token is not valid, the application returns an error.

## Vocabulary

| Meaning | LaTeX | Markdown (from `sections/`) |
|---|---|---|
| Section title | `\section{Loading}` | `# Loading` |
| Lines of a project file | `\src{src/app.py}{12-20}` | `[src/app.py:12-20](../../../../src/app.py#L12-L20)` |
| A whole file or folder | `\src{src/app.py}{}` | `[src/app.py](../../../../src/app.py)` |
| Real excerpt | `\begin{codeblock}{python}{src/app.py}{12-20}` | A line `Source: [src/app.py:12-20](...)`, an empty line, then the fenced block |
| Commands | `\begin{shell}` | A fenced block with `bash` |
| Instructions | `\begin{steps}` with `\item` | Numbered list |
| Advanced concept | `\begin{concept}{Title}` | `> [!NOTE]`, then `> **Title**` |
| Warning | `\begin{warning}` | `> [!WARNING]` |
| Diagram `diagrams/flow.dot` or `.drawio` | `\diagram{flow}{Caption}` | `![Caption](../diagrams/flow.svg)` |
| Image `images/board.png` | `\image{board.png}{Caption}` | `![Caption](../images/board.png)` |
| Sequence diagram | `sequence`, see `diagrams.md` | A `mermaid` block |
| Table | `longtable` with `booktabs`: `\toprule`, `\midrule`, `\bottomrule` | Table |

In LaTeX:

- Write `\_ \% \& \# \$ \{ \}` in normal text and in `\texttt{}`. The arguments of `\src`, `codeblock` and the text in code environments stay as they are.
- A table looks like this. The widths of all columns add up to 0.9 or less:

  ```latex
  \begin{longtable}{p{0.25\linewidth}p{0.6\linewidth}}
  \toprule
  \textbf{Part} & \textbf{What it does} \\
  \midrule
  \endhead
  \texttt{loader} & Finds the backlog and reads the tasks. \src{src/loader.py}{63-82} \\
  \bottomrule
  \end{longtable}
  ```
- A figure that does not fit moves to the next page. In the text, write "the diagram of the parts", not "the diagram below".
- An excerpt has the same lines as the source, with no line removed. For a shorter excerpt, use a shorter range.
- `docproject.py` writes the main file (cover, date, list of sections). Do not edit these parts.

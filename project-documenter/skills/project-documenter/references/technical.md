# Technical document

**Reader:** a developer who is new to the project, or who reviews a part of it. The reader knows how to program and knows common tools. Explain only what is advanced or special to this project, in a `concept` box at the place where it is used.

**After reading, they can** run the project, find the code for a behavior, and make a first change without breaking a rule.

## Sections

Remove a section that has no content in this project. Add one when the project needs it, for example a protocol, a security model or a data pipeline. A large project gets more sections, not less detail.

| Section | It answers |
|---|---|
| What the project is | What problem does it solve, for whom, and what is out of its scope? |
| Run and test | How do I get it running and run the tests? What do I see when it works? |
| Architecture | Which parts exist, inside and outside the project, and how do they talk? One diagram of the context, one of the parts |
| Main flows | What happens, step by step and with function names, in the two to five flows that matter most? One diagram for each flow |
| Components | For each part: its responsibility, its interface, its main types, the patterns that it uses |
| Data and contracts | Which files, tables, messages or APIs exist? Which fields, limits and errors? |
| Configuration and deployment | Which options and variables exist? Where does it run, and how does it get there? |
| How to extend | For the changes that are most likely: which files, in which order, and which test proves it? |
| Rules and traps | What must not change? What surprises a new developer? What do the project documents say that the code does not do? |
| Dependencies | What does each important dependency do here? |
| Code map | Where is each thing? A table of folders and files, with one line for each |

Leave out numbers that change with each commit, such as how many tests exist or pass, the coverage, or the lines of a file. Give the command that shows them.

## Source references

The reader goes from the document to the code. Each statement about behavior has a reference with file and lines: `\src{src/app.py}{12-20}`, or a link in Markdown. One reference for each paragraph or table row is usually enough. Use an excerpt when the code explains the point better than a sentence, and keep it under 25 lines.

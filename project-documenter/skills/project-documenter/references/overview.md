# Overview document

**Reader:** a manager, a product owner or a person from another team. The reader has basic technical knowledge: knows what an API, a database and a server are. The reader does not open the code.

**After reading, they can** explain what the project is for, name its main features, say how its parts and other systems work together, and ask good questions about its limits.

## Sections

Remove a section that has no content in this project. Add one that the context asks for, such as the schedule of a migration or the rules of an audit, only when the repository has evidence for it.

| Section | It answers |
|---|---|
| The project in short | What is it, who uses it, what problem does it solve? This section alone is a complete answer |
| Main features | What can a person do with it? One short paragraph for each feature, with its benefit |
| Architecture | What are the big parts and what does each one do? **Diagram** |
| How the parts work together | What does it exchange with other systems and teams, and what happens if one of them stops? **Diagram** |
| The main flow | What happens from the start to the end, from the point of view of the user? **Diagram or image** |
| Technologies | What is the role of each important technology, in one line? |
| Current state and limits | What works, what is missing, what is a risk? Only with evidence in the repository |

## What the text looks like

- It speaks about people, parts and results: "the booking system prepares the machine". Class names, function names, file paths and code stay out.
- A machine has its role as its name: "build server", "lab machine".
- A diagram has names that the reader uses. Three to eight boxes are enough for most of them.
- Features come from the code and the interface. A plan or an open task is a plan, and the text says so.
- An advanced concept that the reader needs, such as snapshot or encryption at rest, gets a `concept` box of two to four sentences.
- Existing images of the repository, such as a logo or a screen, can enter after you look at them for private data.

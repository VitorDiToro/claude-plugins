# Update or change an existing document

The manifest has the hash of each file that a section was made from. Work only on the sections that the script names. Do not read, write or verify the others, except as step 6 says.

```bash
python3 SKILL/scripts/docproject.py status --repo REPO --out DOC
```

Use the profile, format and language of the status. Add `--language CODE` only if the user names a language for the document.

## The user asks for an update

1. `up_to_date: true`: tell the user that nothing changed, and stop.
2. `language_changed: true`, or the user asks for a new document from zero: run `init` with `--replace`. It copies the old document to `previous/` first. Then continue with section 3 of `SKILL.md`.
3. `complete: false`: an earlier run stopped before the end. Keep the sections that exist, and write the ones that are missing. If the user wants the other document and not this one, `init` needs `--ignore-unfinished`.
4. Look at the changes once, for all sections: `git -C REPO diff COMMIT -- FILES`, with the `commit` of the status (without `-dirty`) and all the `changed_sources`. If there is no commit, read the files.
5. Work on each section that is not `skip`. Read `writing-style.md` and `diagrams.md` before you write new text or a new diagram.

| `action` | Do |
|---|---|
| `skip` | Nothing |
| `verify` | The user edited it. Do not change the text of the user. Start the verifier. Tell the user about the problems that it finds, then `record --kept FILES` |
| `recheck` | You wrote it in an earlier run, and its report is missing. Start the verifier, and correct the section as in section 4 of `SKILL.md` |
| `update` | Compare the section with the changes. Then do one of the three rows below |
| → the section says something that is now wrong or missing | Correct it, `record --rewritten FILES --compared --unverified`, start the verifier |
| → only line numbers moved | Correct the numbers, run `check_section.py`, `record --rewritten FILES --compared`. No verifier |
| → nothing in the section changes | `record --compared`. No verifier |
| `backup_then_update` | The user edited the text. The same as `update`, after the backup. Keep the words of the user that are still correct |

`--compared` says that you compared the section with all its `changed_sources`. Without it, they stay changed, and `finish` refuses.

| Other field | Do |
|---|---|
| `backup` | Files that the user made or edited. Before you change the section, run `backup FILES` with this list |
| `keep_diagrams` | The user edited these diagrams. Do not change them. If one no longer agrees with the code, tell the user. Pass them to `record --kept` |
| `missing_outputs` | A file was deleted. If the section no longer uses it, remove the reference. If it does, make it again |
| `stale_screenshots` | Tell the user that these screens can be old. Make new ones only if the user asks |
| `unrecorded_sections` | Files that no `record` knows. Verify and record them |
| `unassigned` | Project files that are new, changed or removed and belong to no section. Read them. If one matters to the reader, update the section that it belongs to, or write a new section. Then `finish --accept-unassigned` for the others |
| `build` | `missing` or `stale`: run `build.sh` at the end, also when no section changed |

6. A change can also make a `skip` section wrong. Search all sections for the old names and values (`grep -n`), and correct the ones that have them.
7. If a section no longer applies, `drop --section ID`.
8. Finish with section 5 of `SKILL.md`. Tell the user which sections changed and why, and which ones stayed the same.

## The user asks for a specific change

"Make diagram 2 editable" or "correct section 4": change only that. If the user edited the file before, run `backup FILES` first. Then record, verify and build as for a new section. Do not run `finish`: the cover keeps the commit that the whole document describes. Tell the user if `status` shows other sections that are out of date, or project files in `unassigned`, and do not change them.

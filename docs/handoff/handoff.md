# Handoff — find / scan / registry move, implemented

## Executive summary

1. The work this document used to plan is **done and committed**.
   `sourceget` is installed at `~/.local/bin/sourceget` and answers from
   `~/.sourceget/repos.json`. **Two commits are unpushed** (`ahead 2`): the
   registry sort and the exact-match change, both from 2026-08-03. Pushing is
   the owner's step — see item 7.
2. Read [`README.md`](../../README.md) first — it is the contract for all four
   commands. [`CONTEXT.md`](../../CONTEXT.md) is the glossary,
   [`docs/adr/`](../adr/) the three structural decisions.
3. 131 tests: `python3 -m pytest test_sourceget.py -q`. Keep them green.
4. **Never write to `~/.sourceget/repos.json`.** Point tests at a copy with
   `-c`. It names private projects, and it is the only copy — though it is now
   under git itself, which the Landmines section explains.
5. The 8 formerly-unclassified fixtures are spent: the owner classified them
   with interactive `scan` on 2026-08-02. `scan --json` now reports 0 and
   exits 0. Do not reclassify anything, and do not restore the old state.
6. This repository's origin is public. Never put a private repository name,
   path or remote into a tracked file — check before every commit, because
   the owner pushes promptly.
7. **Never run `git push`.** Pushing is the owner's manual step, always.
   Commit when asked, then stop and report the branch as ahead.
8. Nothing is blocked. `git log --oneline -- sourceget.py` lists **eleven**
   commits (below). Correcting an error in the previous version of this file:
   `Retire the in-repo config, and document the tool` was listed there but does
   not touch `sourceget.py`, and the opening `rename` was missing. Re-derive
   the list from git rather than from this file if it matters.
9. **One thing is deliberately unfinished**: the real Registry on disk is not
   sorted yet. See Open item 1.

---

## Where things stand

| | |
|---|---|
| Code | `sourceget.py`, one file, stdlib only, Python 3.9 floor. Four commands: `sync` / `find` / `scan` / `help`. |
| Tests | `test_sourceget.py`, 131 passing. They build registries in `tmp_path` and never read the real one. |
| Docs | `README.md` (commands, exit codes, registry format, an agent section), `CONTEXT.md` (glossary), `docs/adr/` (the three decisions). |
| Install | `install.sh`, idempotent; refuses to replace a symlink or file it did not create, and never touches an existing Registry. |
| Registry | `~/.sourceget/repos.json`: **48 Tracked, 7 Untracked, 1 Ignored**, `base_dir` is `~/code/skills` as authored. Not written by any session since the owner's interactive `scan` of 2026-08-02; the pre-scan copy survives as `repos.json.bak`. |
| Old config | The in-repo `repos.json` is gone from the working tree and the index, and is git-ignored. Its 39 entries were verified identical in the migrated Registry first. Pushed history keeps its copy, deliberately not rewritten. |
| Tree | 55 findable entries resolve to a directory; 0 unclassified, **8 stale** (Tracked entries not cloned yet, so `scan --json` still exits 0). |

Per-change rationale lives in the commit messages; do not re-derive it here.
`git log --oneline -- sourceget.py` finds them, newest last:

```
rename
Read the registry from ~/.sourceget/repos.json
Write the registry through one formatter instead of regex patches
Match queries case-insensitively, through one ranked function
Put every command behind an explicit subcommand
Add find, answering only from the registry
Walk the tree, and name the two directions drift runs in
Have sync report drift, in one line, and repair nothing
Add scan, the only command that resolves drift
Sort every class, on the way in and on the way out
Match exactly first, and never fall back in silence
```

`Retire the in-repo config, and document the tool` sits between the last two
groups in the full log; it changed the docs and deleted the old config, not the
script.

## Decisions taken during implementation

The original contract left these open. All are settled, tested, and documented
where a user or an agent would look — this list exists so you do not reopen
them by accident. Reasoning is in the named place, not repeated here.

| Decision | Where it is written down |
|---|---|
| Existence is `is_dir()`, not `exists()` — a repository is a directory | docstring of `find_repos`, README |
| An empty `find` query exits 2 rather than returning the whole tree | `sourceget help find`, README |
| Globs anchor on the whole identity, as `sync` always did (`*cc*`, not `cc*`) | `rank()` docstring, tests |
| `scan` accepts `t`/`u`/`i`/`s` or the full word only — no first-letter match on free text | `CHOICES` comment, README |
| A closed stdin is treated exactly like Ctrl-C: nothing is written | `ask()` |
| `scan` exit 1 means "still unclassified" in both modes; a failed write is 2 | `sourceget help scan` |
| The drift line goes to stdout, with the rest of the progress report | `sourceget help sync` |
| `Registry.base_dir_raw` keeps `~` unexpanded so a rewrite does not pin the file to one machine | dataclass comment, test |
| Writes use a `.bak` **and** an atomic replace (owner-approved addition to the original contract) | `write_registry` docstring |
| A directory in two classes, a duplicate in one, or the old `repos` schema all exit 2 | `load_registry`, tests |
| `find --json`'s `name` is the identity relative to `base_dir` | README, tests |
| Registry order is alphabetical, case-insensitive, imposed on read **and** write | `sort_key` docstring, CONTEXT.md, its commit |
| `find`/`sync` match exactly first, then fall back to fuzzy and announce it | `docs/adr/0003`, `rank()` docstring |
| An exact hit suppresses everything merely similar — it does not merely outrank it | `find_repos` docstring, tests |
| Exact means the whole identity or its trailing segments, on a segment boundary | `rank()` docstring, CONTEXT.md |
| `exact` is false under `--fuzzy` too: the field says which stage answered, not how good the hit looks | ADR-0003, tests |
| `find '*'` survives as a fallback rather than as a special case | ADR-0003, tests |
| A fallback note goes to stderr for `find`, stdout for `sync` (where the progress report lives) | `cmd_sync`, README |

## Landmines

- **The interactive-scan fixtures are spent.** The owner classified all 8 on
  2026-08-02; `scan --json` now reports 0 and exits 0. Do not reclassify
  anything, and do not restore the old state from `repos.json.bak`.
- **The real Registry is private. It *does* now have history** — `~/.sourceget`
  is a git repository with a remote, one commit, and a `.gitignore` that
  excludes `repos.json.*`. The earlier "no version history" warning, and the
  same claim in `README.md` and ADR-0002, describe the design intent, not this
  machine. Still never point a test, a script or an interactive `scan` at it:
  copy it and use `-c`. A `git checkout` there is now a real undo, which is
  what makes a one-off normalising rewrite safe if the owner ever wants one.
- **The public origin.** Verify before committing:
  `git grep -il <name>` over tracked files, and `git log --all -S<name>`.
  And never `git push` — that step is the owner's, by hand.
- **Python 3.9.** `from __future__ import annotations` is what keeps the
  `str | None` hints working; `Path.is_relative_to` is the newest API used.
- **Interactive `rm` alias.** In this shell `rm` prompts and, with no stdin,
  silently does nothing. Use `command rm -f` when a deletion must happen, and
  check afterwards.

## Open items

1. **Open, by the owner's decision: the real Registry is not sorted on disk.**
   The code sorts on load and on write, so `find` and `sync` already behave as
   though it were, and the file normalises itself the next time anything
   writes it. But nothing writes it on its own: the tree has 0 unclassified,
   so `scan` returns early without writing, and `sync` only writes when it
   discovers a blank remote URL. The owner was asked and chose not to rewrite
   the file as part of this work. If that changes, the safe move is
   `load_registry` + `write_registry` on it once, having first checked
   `cd ~/.sourceget && git status --short` is empty so the diff is reviewable
   and `git checkout` is a full undo.
2. **Resolved: the "automatic" push was the owner pushing by hand.** The nine
   implementation commits reached `origin/main` because the owner pushed them
   manually, outside the session; there is no hidden mechanism, and pushes
   in later sessions confirm nothing fires on its own. The caution survives
   in a simpler form: the origin is public and the owner pushes promptly, so
   check every commit for private names before it is made.
3. **Resolved: the owner ran the interactive `scan` for real** on 2026-08-02
   and classified all 8 fixtures (1 Tracked, 6 Untracked, 1 Ignored). The
   write went through `write_registry` — `.bak` plus atomic replace — as
   designed, which closes the last untested path.
4. **Pre-existing lint.** `die()` is annotated `-> "typing.NoReturn"` with a
   `# noqa: F821` and no `typing` import. Harmless under
   `from __future__ import annotations`; left alone as it predates this work.

## Suggested skills

- `superpowers:test-driven-development` — the whole file was built this way;
  every behaviour above has a test that states *why* it matters. Match it.
- `superpowers:verification-before-completion` — the standard here is evidence
  (exit codes, counts, mtimes), not "should work".
- `mattpocock-skills:domain-modeling` — if a term shifts, update `CONTEXT.md`
  in the same commit rather than letting it drift.
- `ecc:python-reviewer` or `mattpocock-skills:code-review` before a commit
  that changes behaviour.

The project's own `CLAUDE.md` applies — in particular surgical changes and
failing loud.

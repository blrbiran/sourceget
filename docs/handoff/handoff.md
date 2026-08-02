# Handoff — find / scan / registry move, implemented

## Executive summary

1. The work this document used to plan is **done, committed and pushed**.
   `sourceget` is installed at `~/.local/bin/sourceget` and answers from
   `~/.sourceget/repos.json`.
2. Read [`README.md`](../../README.md) first — it is the contract for all four
   commands. [`CONTEXT.md`](../../CONTEXT.md) is the glossary,
   [`docs/adr/`](../adr/) the two structural decisions.
3. 105 tests: `python3 -m pytest test_sourceget.py -q`. Keep them green.
4. **Never write to `~/.sourceget/repos.json`.** Point tests at a copy with
   `-c`. It is the only copy of a list with no version history.
5. The 8 formerly-unclassified fixtures are spent: the owner classified them
   with interactive `scan` on 2026-08-02. `scan --json` now reports 0 and
   exits 0. Do not reclassify anything, and do not restore the old state.
6. This repository's origin is public. Never put a private repository name,
   path or remote into a tracked file — check before every commit, because
   the owner pushes promptly.
7. **Never run `git push`.** Pushing is the owner's manual step, always.
   Commit when asked, then stop and report the branch as ahead.
8. Nothing is blocked. The implementation is the nine commits that touch
   `sourceget.py` (listed below, `git log --oneline -- sourceget.py`);
   anything after them in the log only tends this handoff.

---

## Where things stand

| | |
|---|---|
| Code | `sourceget.py`, one file, stdlib only, Python 3.9 floor. Four commands: `sync` / `find` / `scan` / `help`. |
| Tests | `test_sourceget.py`, 105 passing. They build registries in `tmp_path` and never read the real one. |
| Docs | `README.md` (commands, exit codes, registry format, an agent section), `CONTEXT.md` (glossary), `docs/adr/` (the two decisions). |
| Install | `install.sh`, idempotent; refuses to replace a symlink or file it did not create, and never touches an existing Registry. |
| Registry | `~/.sourceget/repos.json`: 40 Tracked, 7 Untracked, 1 Ignored. Untouched throughout the implementation; written once since, by the owner's own interactive `scan` (2026-08-02 22:51). The pre-scan copy survives as `repos.json.bak`. |
| Old config | The in-repo `repos.json` is gone from the working tree and the index, and is git-ignored. Its 39 entries were verified identical in the migrated Registry first. Pushed history keeps its copy, deliberately not rewritten. |
| Tree | 48 repositories on disk, all classified, 0 stale. Walk costs ~26 ms. |

Per-change rationale lives in the commit messages; do not re-derive it here.
`git log --oneline -- sourceget.py` finds them, newest last:

```
Read the registry from ~/.sourceget/repos.json
Write the registry through one formatter instead of regex patches
Match queries case-insensitively, through one ranked function
Put every command behind an explicit subcommand
Add find, answering only from the registry
Walk the tree, and name the two directions drift runs in
Have sync report drift, in one line, and repair nothing
Add scan, the only command that resolves drift
Retire the in-repo config, and document the tool
```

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

## Landmines

- **The interactive-scan fixtures are spent.** The owner classified all 8 on
  2026-08-02; `scan --json` now reports 0 and exits 0. Do not reclassify
  anything, and do not restore the old state from `repos.json.bak`.
- **The real Registry is private and has no history.** Never point a test,
  a script or an interactive `scan` at it. Copy it and use `-c`.
- **The public origin.** Verify before committing:
  `git grep -il <name>` over tracked files, and `git log --all -S<name>`.
  And never `git push` — that step is the owner's, by hand.
- **Python 3.9.** `from __future__ import annotations` is what keeps the
  `str | None` hints working; `Path.is_relative_to` is the newest API used.
- **Interactive `rm` alias.** In this shell `rm` prompts and, with no stdin,
  silently does nothing. Use `command rm -f` when a deletion must happen, and
  check afterwards.

## Open items

1. **Resolved: the "automatic" push was the owner pushing by hand.** The nine
   implementation commits reached `origin/main` because the owner pushed them
   manually, outside the session; there is no hidden mechanism, and pushes
   in later sessions confirm nothing fires on its own. The caution survives
   in a simpler form: the origin is public and the owner pushes promptly, so
   check every commit for private names before it is made.
2. **Resolved: the owner ran the interactive `scan` for real** on 2026-08-02
   and classified all 8 fixtures (1 Tracked, 6 Untracked, 1 Ignored). The
   write went through `write_registry` — `.bak` plus atomic replace — as
   designed, which closes the last untested path.
3. **Pre-existing lint.** `die()` is annotated `-> "typing.NoReturn"` with a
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

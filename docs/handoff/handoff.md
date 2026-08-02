# Handoff — implementing find / scan / registry move

## Executive summary

1. A design-only session settled three new features; **no code was written**.
   `sourceget.py` is untouched and still works against its old config path.
2. Read first, in order: [`CONTEXT.md`](../../CONTEXT.md) (vocabulary),
   [`docs/adr/`](../adr/) (two decisions and why), and
   [`repos.example.json`](../../repos.example.json) (the new config schema).
3. Your job is the code. The behaviour contract that is *not* in those files is
   the table in [Decisions](#decisions-not-recorded-elsewhere) below — treat it
   as settled, not as suggestions.
4. `~/.sourceget/repos.json` already exists with the migrated registry. Do not
   regenerate it; do not commit it; it is deliberately outside version control.
5. The registry is deliberately incomplete — see [Landmines](#landmines) before
   you "fix" it.
6. This repository has a **public** origin. Never write a private repository
   name, path, or remote identity into a tracked file.

---

## Where things stand

| | |
|---|---|
| Code | Untouched. `sourceget.py` still resolves its config next to itself. |
| Docs | `CONTEXT.md`, `docs/adr/0001`, `docs/adr/0002`, `repos.example.json` — committed in the design-docs commit (`git log --oneline -- CONTEXT.md` finds it). |
| Registry | `~/.sourceget/repos.json` written and verified: 39 tracked, 1 untracked, 0 ignored, no stale entries. |
| Working tree | Clean apart from this document. |

The old `repos.json` is still in the repository and still tracked, on purpose —
removing it before the code moves would leave a window where the tool is broken.

## Decisions not recorded elsewhere

Settled with the owner one question at a time. The *why* for the two structural
ones is in `docs/adr/`; everything below is the behaviour contract.

### Command surface

| | |
|---|---|
| Subcommands | `sync` / `find` / `scan` / `help`. All explicit — no implicit default, so a directory named `find` stays syncable as `sync find`. |
| Install | `~/.local/bin/sourceget` symlinked to `sourceget.py` (+x). Matches the existing convention in that directory. |
| Config lookup | `--config` > `$SOURCEGET_CONFIG` > `~/.sourceget/repos.json`. **No** fallback to a script-adjacent file. Missing config exits 2 with a copy-pasteable init command. |
| `help` | `help` and `help <cmd>` alias `--help`. Each subcommand's description must state its exit codes and its stdout/stderr split — that is the part an agent needs and a human does not. No `help --json`. |
| `--json` | `find` and `scan` only. Not `sync`: its output is a progress report, and its exit code already carries the outcome. |

### find

| | |
|---|---|
| Source | Registry only (ADR-0001), Tracked + Untracked, Ignored never. |
| Existence | Every candidate is verified on disk before being returned. A path to something absent is worse than no answer. |
| Matching | Case-insensitive substring + glob. Eight repositories in this tree carry capitals, and an agent will type them lowercase. |
| Ranking | basename exact > basename prefix > basename substring > full relative-path substring > glob. Ties alphabetical. |
| stdout | Absolute paths, one per line, nothing else. |
| stderr | On multiple hits, one line: `N matches for 'q', showing all`. Silent under `--json`. |
| Exit | 0 hit, 1 no hit. 2 stays reserved for config errors. |
| `--json` | `{"query", "count", "matches":[{"name","path","synced","remote"}]}`. `synced` rather than a class name, because what an agent needs to know is the consequence: `true` means sync pulls over this checkout, so treat it as read-only. |

### scan

| | |
|---|---|
| Discovery | Walk Base Dir; on hitting a `.git`, record and stop descending. |
| Prompt | One repository at a time: `[t]racked` / `[u]ntracked` / `[i]gnored` / `[s]kip`. Skip means "ask again next time"; the other three are permanent. |
| Write | Only after every question is answered. Ctrl-C writes nothing — never leave a half-classified registry. |
| Self | The checkout containing the running script is classified Untracked **without asking**, with a notice. The answer is always the same, and asking again on every machine is noise. Detect via `Path(__file__).resolve()`, which follows the bin symlink to the real file inside Base Dir. |
| `--json` | Non-interactive. Reports unclassified repositories and stale entries. Exit 1 if any unclassified, 0 if clean. Interactive prompting would hang an agent on stdin. |

### sync

| | |
|---|---|
| Drift | Reports unclassified repositories in one line at the top, never prompts. |
| Matching | Shares one `match()` with `find`, so both are case-insensitive. Previously `sync ecc` matched nothing while the directory `ECC` existed; that inconsistency is the kind an agent cannot debug. |
| Stale entries | Reported, never deleted automatically. Normal for a Tracked entry not yet cloned. |

### Config writes

| | |
|---|---|
| Method | `json.load` → mutate → **own formatter** that re-aligns values. Column alignment is regenerated, not preserved. |
| Delete | The regex implementation in `patch_config` goes. It exists to protect hand-maintained alignment that 5 of 39 entries had already lost, and it cannot express "insert a key" or "create a missing list". All three write operations — fill blank URL, add entry, drop entry — go through one path. |
| Safety | Copy to `repos.json.bak` (single, overwritten) before writing; re-parse the generated text and assert the intended keys round-trip before committing it to disk. This guard already caught a real formatter bug during the migration. |
| Keys | `base_dir`, `tracked_repos` (dir → URL), `untracked_repos` (dir → URL), `ignored_repos` (list). Untracked keeps a URL so `find --json` can report `remote` without shelling out to git per hit; scan fills it from the checkout's origin, empty string when there is none. Ignored is a bare list — a URL for something never synced and never findable is noise. |

## Open items

1. **Retiring the old config.** `git rm --cached repos.json`, add it to
   `.gitignore`, and delete the working copy only once the new path is proven.
   This belongs in the same commit as the code change, not before it. The
   already-pushed history keeps its copy — deliberately not rewritten.

## Landmines

- **Do not complete the registry.** Eight checkouts under Base Dir are
  deliberately left unclassified: they are the owner's fixtures for exercising
  `scan`'s interactive classification. Classifying them by hand destroys the
  only realistic test case. `scan` should find exactly eight of them.
- **Self-reference.** sourceget lives inside its own Base Dir. Anything that
  walks the tree will find the tool itself.
- **Python 3.9.** The default `python3` here is 3.9. `sourceget.py` relies on
  `from __future__ import annotations` for its `str | None` hints — keep it.
- **The rename is behavioural.** `sync ecc` starts matching `ECC`. Intended, but
  say so in the help text.
- **`--config` still has to work** for anyone who kept a config elsewhere.

## Suggested skills

- `mattpocock-skills:implement` — for the build itself.
- `mattpocock-skills:tdd` — the matching, ranking, and formatter round-trip are
  small pure functions and the natural place to start with tests.
- `mattpocock-skills:domain-modeling` — if any term shifts, update `CONTEXT.md`
  in the same commit rather than letting it drift.
- `mattpocock-skills:code-review` or the `ecc:python-reviewer` agent before the
  final commit.

The project's own `CLAUDE.md` rules apply — in particular surgical changes,
loud failure, and the per-task token budget.

# Handoff — sourceget

## Start here

1. `sourceget` is built, tested and installed at `~/.local/bin/sourceget`; it
   answers from `~/.sourceget/repos.json`. Nothing is blocked.
2. Read [`README.md`](../../README.md) — the contract for all four commands.
   Then [`CONTEXT.md`](../../CONTEXT.md) (glossary) and [`docs/adr/`](../adr/).
3. `python3 -m pytest test_sourceget.py -q` must stay green before any commit.
4. **Never write `~/.sourceget/repos.json`.** Copy it and point `-c` at the copy.
5. **Never run `git push`.** That is the owner's step, and they do it promptly.
   Expect unpushed commits: `git log --oneline origin/main..HEAD`.
6. The origin is public: before every commit, check no private repository name
   or absolute home path reached a tracked file.
7. Nothing is half-done. Open items are decisions parked by the owner, not
   work left behind — read them before proposing either one again.
8. Per-change rationale is in the commit messages, not here:
   `git log --oneline -- sourceget.py`.
9. One thing is waiting on the owner, not on you: `srcget` exists in
   `install.sh` but is not linked on this machine until they re-run it.

---

## Where things stand

| | |
|---|---|
| Code | `sourceget.py`, one file, stdlib only, Python 3.9 floor. Commands: `sync` / `find` / `scan` / `help`. |
| Tests | `test_sourceget.py`. They build registries in `tmp_path` and never read the real one. Count changes as work lands — run them rather than trusting a number written here. |
| Docs | `README.md` (commands, exit codes, registry format, an agent section), `CONTEXT.md` (glossary), `docs/adr/` (four decisions). |
| Install | `install.sh`, idempotent; links both `sourceget` and `srcget`. Refuses to replace a symlink or file it did not create — fatally for the canonical name, as a note for the short one — and never touches an existing Registry. |
| Registry | `~/.sourceget/repos.json`, roughly 50 Tracked plus a handful of Untracked and one Ignored; `base_dir` is `~/code/skills` as authored. Re-derive counts with `scan --json` against a copy rather than quoting this row. |
| Tree | 0 unclassified. A handful of Tracked entries are stale — not cloned yet, which is normal and keeps `scan --json` at exit 0. |

## What the 2026-08-05 session added

Four features, one commit each, specified by grilling before any code was
written. Read the commit messages for the reasoning — none of it is repeated
here. Find them with `git log --oneline -5 -- sourceget.py install.sh`; the
subjects begin "Install a short name", "Say which repositories are still
running", "Ask for several repositories at once", "Recognise a repository that
moved".

| | |
|---|---|
| `srcget` | A second symlink. Same program, same `prog` in help, so one canonical name survives in every message. |
| sync's live line | Names what is still running, redrawn in place. stderr, terminal only. |
| Several names at once | `find a b c` and `sync a b c`, each name resolved on its own. Exit codes tightened; `find --json` grew `unmatched` and per-hit attribution. |
| Relocation | A moved repository is offered as a move rather than duplicated. [ADR-0004](../adr/0004-a-moved-repository-is-offered-as-a-move.md). |

A fifth request — detect an archived upstream — was closed with no code by the
owner's decision. See Open items.

## Decisions already settled

Do not reopen these by accident. The reasoning lives in the named place; this
table is only a map to it.

| Decision | Where it is written down |
|---|---|
| Existence is `is_dir()`, not `exists()` — a repository is a directory | `find_repos` docstring, README |
| An empty `find` query exits 2 rather than returning the whole tree | `sourceget help find`, README |
| Globs anchor on the whole identity, as `sync` always did (`*cc*`, not `cc*`) | `rank()` docstring, tests |
| `scan` accepts `t`/`u`/`i`/`s` or the full word only — no first-letter match on free text | `CHOICES` comment, README |
| A closed stdin is treated exactly like Ctrl-C: nothing is written | `ask()` |
| `scan` exit 1 means "still unclassified" in both modes; a failed write is 2 | `sourceget help scan` |
| The drift line goes to stdout, with the rest of the progress report | `sourceget help sync` |
| `Registry.base_dir_raw` keeps `~` unexpanded so a rewrite does not pin the file to one machine | dataclass comment, test |
| Writes use a `.bak` **and** an atomic replace | `write_registry` docstring |
| A directory in two classes, a duplicate in one, or the old `repos` schema all exit 2 | `load_registry`, tests |
| `find --json`'s `name` is the identity relative to `base_dir` | README, tests |
| Registry order is alphabetical, case-insensitive, imposed on read **and** write | `sort_key` docstring, CONTEXT.md |
| `find`/`sync` match exactly first, then fall back to fuzzy and announce it | [ADR-0003](../adr/0003-lookup-matches-exactly-and-announces-a-fallback.md) |
| An exact hit suppresses everything merely similar — it does not merely outrank it | `find_repos` docstring, tests |
| Exact means the whole identity or its trailing segments, on a segment boundary | `rank()` docstring, CONTEXT.md |
| `exact` is false under `--fuzzy` too: the field says which stage answered, not how good the hit looks | ADR-0003, tests |
| `find '*'` survives as a fallback rather than as a special case | ADR-0003, tests |
| A fallback note goes to stderr for `find`, stdout for `sync` (where the progress report lives) | `cmd_sync`, README |
| `find` and `sync` take several names, each resolved on its own; one exact hit never cancels another's fallback | [ADR-0003](../adr/0003-lookup-matches-exactly-and-announces-a-fallback.md), "Amended" |
| Every name must be answered: `find` exits 1 on any miss, `sync` exits 2 before touching anything | ADR-0003 "Amended", tests |
| The "no match" note is printed only when more than one name was asked | `cmd_find` comment, ADR-0003 |
| A Relocation is proved by the origin URL, never by a matching name, and only when it is unambiguous | [ADR-0004](../adr/0004-a-moved-repository-is-offered-as-a-move.md) |
| `scan` asks before moving an entry; `sync` skips a moved-looking entry rather than cloning it back | ADR-0004 |
| An unconfirmed move stays listed as unclassified *and* stale in `scan --json` | ADR-0004, tests |
| Ignored is never a Relocation candidate — a bare list keeps no URL | `find_relocations` docstring, ADR-0004 |
| The sync status line is stderr-and-terminal-only; stdout keeps its contract | `Live` docstring, README |
| Upstream "archived" is deliberately not detected | Open items |

## Landmines

- **The interactive-`scan` fixtures are spent.** The owner classified the last
  batch by hand on 2026-08-02. Do not reclassify anything, and do not restore
  an older state from `repos.json.bak`.
- **The real Registry is private, and it does have history.** `~/.sourceget` is
  itself a git repository with a remote; its `.gitignore` excludes
  `repos.json.*`. The "no version history" line in `README.md` and ADR-0002
  states the design intent, not the state of this machine. Still never point a
  test, a script or an interactive `scan` at the real file — copy it, use `-c`.
  A `git checkout` there is a real undo, which is what would make a one-off
  normalising rewrite safe if the owner ever asks for one.
- **The public origin, and a fast pusher.** Assume anything committed is public
  within minutes. Before committing, grep the added lines for real registry
  entry names and for `/Users/<name>/...` absolute paths; an absolute home path
  slipped into this very file once and had to be caught before it was pushed.
  Verify with `git grep -il <name>` over tracked files and `git log --all -S<name>`.
- **The tests never run git.** `make_repo()` creates a bare `.git` *directory*,
  nothing more, so anything that shells out returns failure. Code reading a
  remote must be stubbed: there is a `no_git_calls` fixture, and
  `origin_is(monkeypatch, url)` for the relocation tests. `replies(monkeypatch,
  ...)` feeds `scan`'s prompts and fails the test — rather than hanging — if
  more questions are asked than answers given. Writing a test that quietly
  depends on a real git binary is the easiest way to make this suite flaky.
- **Python 3.9.** `from __future__ import annotations` is what keeps the
  `str | None` hints working; `Path.is_relative_to` is the newest API used.
- **Interactive `rm` alias.** In this shell `rm` prompts and, with no stdin,
  silently does nothing. Use `command rm -f` when a deletion must happen, then
  check that it did. The same applies to `cp` over an existing file.

## Open items

1. **Open, by the owner's decision: the real Registry is not sorted on disk.**
   The code sorts on load and on write, so `find` and `sync` already behave as
   though it were, and the file will normalise itself the next time anything
   writes it. But nothing writes it unprompted: with 0 unclassified, `scan`
   returns early without writing, and `sync` only writes when it discovers a
   blank remote URL. The owner was asked during the 2026-08-03 session and
   chose to leave the file alone. If that changes, the safe move is one
   `load_registry` + `write_registry` pass over it, after confirming
   `cd ~/.sourceget && git status --short` is empty — so the diff is reviewable
   and `git checkout` is a full undo.
2. **Closed by decision, not by work: upstream archiving.** The owner was
   asked on 2026-08-05 what should happen when a Tracked repository's upstream
   is archived, and chose to do nothing. Do not reopen it without them. The
   reasoning: git has no notion of archived, so an archived repository clones
   and pulls exactly as before and `sync` never fails on it; detecting the
   state needs a per-host platform API, a token and a network call, which
   contradicts "one file, no dependencies"; and the only action worth taking
   afterwards — stop syncing it, keep it findable — is already what Untracked
   means. What is genuinely missing is a way to *reclassify* an entry that is
   already classified (`scan` only asks about ones it does not know), so today
   that is a hand-edit of `repos.json`. It was judged too small to reverse
   later to be worth an ADR.
3. **Pre-existing lint.** `die()` is annotated `-> "typing.NoReturn"` with a
   `# noqa: F821` and no `typing` import. Harmless under
   `from __future__ import annotations`; left alone as it predates this work.

Two earlier open items are closed and need no further action: the "mysterious"
pushes were the owner pushing by hand, and the owner's real interactive `scan`
exercised the `.bak`-plus-atomic-replace write path end to end.

## Suggested skills

- `mattpocock-skills:grilling` with `mattpocock-skills:domain-modeling` — how
  the 2026-08-03 and 2026-08-05 changes were specified, and the expected way in.
  Requirements here reliably collide with decisions already recorded in tests,
  ADRs and commit messages; surfacing the collision *before* coding is what
  this project expects. Two of the five requests in the 2026-08-05 session
  changed shape once the collision was named, and one turned out to need no
  code at all.
- `superpowers:test-driven-development` — every behaviour above has a test that
  states *why* it matters, not just what it does. Match that.
- `superpowers:verification-before-completion` — the standard here is evidence
  (exit codes, counts, diffs), not "should work".
- `ecc:python-reviewer` or `mattpocock-skills:code-review` before any commit
  that changes behaviour.

The project's own `CLAUDE.md` applies — in particular surgical changes, matching
existing conventions, and failing loud rather than quietly narrowing scope.

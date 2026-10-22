# Handoff — sourceget

## Start here

1. `sourceget` is built, tested and installed at `~/.local/bin/sourceget`; it
   answers from `~/.sourceget/repos.json`. Nothing is blocked.
2. Read [`README.md`](../../README.md) — the contract for all five commands
   (`sync`, `find`, `list`/`ls`, `scan`, `help`). Then
   [`CONTEXT.md`](../../CONTEXT.md) (glossary) and [`docs/adr/`](../adr/) (six
   decisions).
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
| Code | `sourceget.py`, one file, stdlib only, Python 3.9 floor. Commands: `sync` / `find` / `list` (alias `ls`) / `scan` / `help`. |
| Tests | `test_sourceget.py`. They build registries in `tmp_path` and never read the real one. Count changes as work lands — run them rather than trusting a number written here. |
| Docs | `README.md` (commands, exit codes, registry format, an agent section), `CONTEXT.md` (glossary), `docs/adr/` (six decisions). |
| Install | `install.sh`, idempotent; links both `sourceget` and `srcget`, and writes a new Registry in the Collections form. Refuses to replace a symlink or file it did not create, and never touches an existing Registry. |
| Registry | `~/.sourceget/repos.json`, still in the **old single-`base_dir` form** on disk (`~/code/skills`). It is read as one Collection and will be rewritten in the new form by the next `scan` that records an answer or `sync` that fills a blank URL — see ADR-0005 and Open item 1. Re-derive counts with `list --json` / `scan --json` against a copy. |
| Tree | 0 unclassified. A couple of entries are stale, which keeps `scan --json` at exit 0. |

## What the 2026-10-21 session added

Five changes, one commit each, specified by grilling before any code was
written. Find them with `git log --oneline -6 -- sourceget.py`; the subjects
begin "Let one Registry hold several base dirs", "Let a Collection name
directories", "Add list (and ls)", "Rank repositories by how actively", "Keep
find's paths first".

| | |
|---|---|
| Collections | `{"collections": {"~/code": {tracked_repos, untracked_repos, ignored_repos, ignored_dirs}}}`. Identity is Collection + relative path; every Lookup asks every Collection. [ADR-0005](../adr/0005-a-registry-holds-several-collections.md). |
| `ignored_dirs` | Per Collection; the walk does not descend into them. Silences `scan` and `sync`'s drift line only — classified entries beneath still work. [ADR-0006](../adr/0006-an-ignored-dir-silences-the-walk-only.md). |
| `list` / `ls` | Tracked + Untracked inventory, missing entries marked, grouped by Collection; `--json` is flat. No git. |
| `list --heat` | 7d / 30d commits, a 14-day-half-life heat index, a 12-week heatmap, ranked across all Collections. Local `git log HEAD` only. |
| `find` output | stdout flushed before stderr notes; the "N matches" note is gone. Answers an agent's complaint about merged streams. |

The sync timeout was reviewed and **left at 600s per git command** by the
owner's decision.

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
| Base dirs keep `~` unexpanded so a rewrite does not pin the file to one machine | `Collection` dataclass, test |
| Writes use a `.bak` **and** an atomic replace | `write_registry` docstring |
| A directory in two classes, a duplicate in one, or the old `repos` schema all exit 2 | `load_collection`, tests |
| `find --json`'s `name` is the identity relative to its `base_dir`, which is reported beside it | README, ADR-0005, tests |
| Registry order is alphabetical, case-insensitive, imposed on read **and** write — classes, `ignored_dirs` and Collections alike | `sort_key` docstring, CONTEXT.md |
| `find`/`sync` match exactly first, then fall back to fuzzy and announce it | [ADR-0003](../adr/0003-lookup-matches-exactly-and-announces-a-fallback.md) |
| An exact hit suppresses everything merely similar — it does not merely outrank it | `find_repos` docstring, tests |
| `find` and `sync` take several names, each resolved on its own; every name must be answered | ADR-0003 "Amended", tests |
| A Relocation is proved by the origin URL only, and may cross Collections | [ADR-0004](../adr/0004-a-moved-repository-is-offered-as-a-move.md), ADR-0005 |
| The sync status line is stderr-and-terminal-only; stdout keeps its contract | `Live` docstring, README |
| Upstream "archived" is deliberately not detected | Open items |
| Top-level key is `collections`, not `base_dirs` or `trees` | ADR-0005 |
| The old single-`base_dir` form is read forever, and replaced on the next write — never rewritten just to migrate | ADR-0005 |
| Overlapping base dirs exit 2 | ADR-0005, tests |
| `scan --json` is always `{"collections": [...]}`, whatever the count | ADR-0005, README |
| `sync` progress lines never carry a base-dir prefix; `scan` prompts do when there are several Collections | ADR-0005 |
| `ignored_dirs` never makes a classified entry an error or stale | ADR-0006, tests |
| `list` never shows Ignored; there is no `--all` | `sourceget help list` |
| Heat: rolling windows, HEAD only, half-life 14d over 90d, `--heat` both shows and sorts, `--json` carries heat only with `--heat` | CONTEXT.md "Heat", commit message, tests |
| No `--paths` flag on `find`; stdout already is only paths | commit message |
| Heatmap: a quiet week is a blank inside a `│` frame (no frame on `?`/`-` rows), header `last 12 weeks`, heights logarithmic up to the table's busiest week — no fixed ceiling | `heatmap()` docstring, tests |
| Sync timeout stays 600s per git command | this file |

## Choices made without the owner, for review

The owner asked for the work to run through and be reviewed at the end. These
were not grilled; each is the recommendation that was applied. Reverse any of
them with a small commit.

- `list --json` is one flat array with `base_dir` per entry (like
  `find --json`), not nested per Collection.
- `list --heat` text output is one ranking across Collections, not grouped.
- Heat uses committer time (`%ct`), i.e. when a commit landed on the branch.
- A checkout with no readable history shows `?` (reason on stderr), ranked
  after readable ones and before missing ones.
- An entry in `ignored_dirs` that is itself a repository is not reported
  either; duplicates inside `ignored_dirs` exit 2.

## Landmines

- **The interactive-`scan` fixtures are spent.** The owner classified the last
  batch by hand on 2026-08-02. Do not reclassify anything, and do not restore
  an older state from `repos.json.bak`.
- **The real Registry is private, and it does have history.** `~/.sourceget` is
  itself a git repository with a remote; its `.gitignore` excludes
  `repos.json.*`. The "no version history" line in `README.md` and ADR-0002
  states the design intent, not the state of this machine. Still never point a
  test, a script or an interactive `scan` at the real file — copy it, use `-c`.
  On 2026-10-21 that repository already had an uncommitted change to
  `repos.json` (nine added lines, dated before this session's work). It is the
  owner's; leave it alone.
- **The public origin, and a fast pusher.** Assume anything committed is public
  within minutes. Before committing, grep the added lines for real registry
  entry names and for `/Users/<name>/...` absolute paths. Verify with
  `git grep -il <name>` over tracked files and `git log --all -S<name>`. A name
  already present in tracked files at HEAD (`ccloop`, `ast-grep`, ...) is
  already public.
- **The tests never run git.** `make_repo()` creates a bare `.git` *directory*,
  nothing more, so anything that shells out returns failure. Code reading a
  remote or history must be stubbed: `no_git_calls`, `origin_is(monkeypatch,
  url)` for relocations, `history(monkeypatch, {...})` for heat. `replies(...)`
  feeds `scan`'s prompts and fails rather than hangs when it runs out. The one
  subprocess in the suite runs `sourceget.py` itself (to test stream order),
  never git.
- **Stale is not "absent from the walk".** Since `ignored_dirs`, the walk
  skips some directories, so `find_drift` exempts entries beneath one whose
  checkout exists. Any new code deciding what is stale must keep that.
- **Two Collections may hold the same identity.** Anything keyed by name
  alone collides; key by path, as `find_all` and `Live` (via `key=repo.path`)
  do. `sync`'s progress lines show bare names by the owner's choice, so two
  same-named repositories read alike there — accepted, not a bug.
- **`run_git` folds stderr into stdout.** Parse its output defensively, as
  `heat_of` does (digits only); a warning can arrive with exit 0.
- **Python 3.9.** `from __future__ import annotations` is what keeps the
  `str | None` hints working; `Path.is_relative_to` is the newest API used.
- **Interactive `rm` alias.** In this shell `rm` prompts and, with no stdin,
  silently does nothing. Use `command rm -f` when a deletion must happen, then
  check that it did. The same applies to `cp` over an existing file.

## Open items

1. **Open, by the owner's decision: the real Registry is not rewritten
   unprompted.** It is still unsorted and still in the old single-`base_dir`
   form. Both normalise on the next write, and the code already behaves as
   though they had. If the owner ever wants it done now: confirm
   `cd ~/.sourceget && git status --short` is empty first (it was not on
   2026-10-21), then one `load_registry` + `write_registry` pass, so the diff
   is reviewable and `git checkout` is a full undo.
2. **Closed by decision, not by work: upstream archiving.** The owner chose on
   2026-08-05 to do nothing when a Tracked repository's upstream is archived.
   Do not reopen it without them: detection needs a per-host API, a token and
   a network call, contradicting "one file, no dependencies", and the only
   action worth taking — stop syncing, keep findable — is already what
   Untracked means. Reclassifying an already-classified entry is still a
   hand-edit of `repos.json`.
3. **Pre-existing lint.** `die()` is annotated `-> "typing.NoReturn"` with a
   `# noqa: F821` and no `typing` import. Harmless; left alone.

## Suggested skills

- `mattpocock-skills:grilling` with `mattpocock-skills:domain-modeling` — how
  every change here was specified. Requirements reliably collide with
  decisions already recorded in tests, ADRs and commit messages; surfacing the
  collision *before* coding is what this project expects.
- `superpowers:test-driven-development` — every behaviour has a test that
  states *why* it matters. Match that, and check a new test fails without the
  change (the stream-order test was checked that way).
- `superpowers:verification-before-completion` — the standard is evidence
  (exit codes, counts, diffs), not "should work".
- `ecc:python-reviewer` before any commit that changes behaviour.

The project's own `CLAUDE.md` applies — in particular surgical changes, matching
existing conventions, and failing loud rather than quietly narrowing scope.

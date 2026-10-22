# sourceget

Keeps a tree of git checkouts in sync, and answers **"where does project X
live?"** — for you at a shell prompt, and for an AI agent that needs an
absolute path it can trust.

One file, no dependencies, Python 3.9 or newer.

```console
$ sourceget find ripgrep
/Users/you/code/tools/ripgrep

$ sourceget sync
=== Syncing 39 repos into /Users/you/code (jobs=8) ===
drift: 2 unclassified - run 'sourceget scan' to review

[ 1/39] = ripgrep       up-to-date
[ 2/39] ^ ast-grep      updated   4f2a91c0e..8b7d3e1a2
...
```

The idea is small: one file lists every repository you care about, and every
answer comes from that list. What is not in the list cannot be found, and
nothing gets added to it without you saying so.

---

## Contents

- [Install](#install)
- [The three classes](#the-three-classes)
- [Commands](#commands)
- [Exit codes](#exit-codes)
- [The Registry](#the-registry)
- [For AI agents](#for-ai-agents)
- [Why lookup answers from the Registry](#why-lookup-answers-from-the-registry)
- [Development](#development)

---

## Install

```bash
git clone https://github.com/blrbiran/sourceget.git
cd sourceget
./install.sh ~/code        # ~/code is where your checkouts live
```

`install.sh` does three things, and refuses rather than overwrite anything it
did not put there itself:

1. makes `sourceget.py` executable;
2. symlinks it to `~/.local/bin/sourceget`, and to `~/.local/bin/srcget` for
   the typing;
3. writes an empty Registry at `~/.sourceget/repos.json`, **only if there is
   none** — an existing one is never touched.

The two names are the same program. `srcget` is a shortcut rather than a
second command, so its help and error messages still say `sourceget`, and
something else already holding that short name is a note rather than a failed
install — the canonical name is the only one worth stopping for.

Then classify what you have:

```bash
sourceget scan
```

It is safe to run `install.sh` again; it changes nothing already in place.
`$SOURCEGET_BIN_DIR` and `$SOURCEGET_CONFIG` override where the symlink and
the Registry go.

To install by hand, skip the script: any `sourceget.py` on your `PATH` and any
Registry at `~/.sourceget/repos.json` works the same way.

---

## The three classes

Every repository sourceget knows about is in exactly one class. The two
questions that matter are *do we sync it* and *can it be found*:

| Class | Synced | Findable | What it is |
|---|---|---|---|
| **Tracked** | yes | yes | Someone else's project you follow. `sync` pulls over it, so it is a **disposable reference copy** — work left there is lost. |
| **Untracked** | no | yes | A project whose git you drive yourself. The path still has to be discoverable; the working tree stays yours. |
| **Ignored** | no | no | Scratch and temporary checkouts that must not show up in any result. |

Three more terms you will meet in the output:

- **Unclassified** — a repository on disk that is in no class. `find` cannot
  answer for it. Every command that walks the tree says how many there are;
  only `scan` resolves them.
- **Stale** — a classified entry with nothing on disk. Perfectly normal for a
  Tracked entry you have not cloned yet. Reported, never removed for you.
- **Relocation** — both of those at once, proved to be one repository by its
  origin: something you moved. `scan` offers it as a move; `sync` refuses to
  clone the old path back. See
  [ADR-0004](docs/adr/0004-a-moved-repository-is-offered-as-a-move.md).

A repository is identified by its path **relative to the base dir it lives
under** — `ripgrep`, or `tools/ripgrep`. A Registry may hold several base dirs,
each with its own classes (a **Collection**); the same path under two of them
is two repositories. Walking stops at each repository, so submodules, git
worktrees and vendored clones inside one are never listed separately.

The full glossary is [`CONTEXT.md`](CONTEXT.md).

---

## Commands

Commands are always explicit. There is no default one, which is what lets a
directory named `find` still be synced with `sourceget sync find`.

### `sourceget sync [PATTERN ...]`

Clones or updates every **Tracked** repository, in parallel. For each: `git
pull`, then `git fetch --prune`, then `git submodule update` when there are
submodules. Missing ones are cloned.

Patterns name directories relative to their base dir, in every Collection,
and match the way `find` matches — exactly first, case-insensitively, falling
back to substring and glob, **each pattern on its own**. `sync ccloop` syncs `ccloop` and not
`ccloop-extra`; `sync loop` still pulls everything under `loop/`; `sync ecc`
still selects a directory named `ECC`; `sync ccloop loop` does both. A pattern
matching nothing stops the run with exit `2` before anything is touched,
rather than being dropped because another pattern happened to match. With no
pattern, everything Tracked is synced.

| | |
|---|---|
| `-f`, `--fuzzy` | skip the exact stage; match as substring or glob |
| `--case-sensitive` | match patterns literally |
| `-n`, `--dry-run` | report what would happen, touch nothing |
| `-j N`, `--jobs N` | repositories in parallel (default 8) |
| `-t N`, `--timeout N` | per git command, in seconds (default 600) |
| `--prefer ssh\|http` | rewrite remote URLs to this protocol when cloning |
| `--no-write-back` | do not save discovered remote URLs to the Registry |
| `-c PATH`, `--config PATH` | use this Registry |

An entry whose URL is blank is filled in from the checkout's own `origin` and
saved back. A checkout whose `origin` disagrees with the Registry produces a
warning, not a failure.

Progress lines appear as repositories finish. On a terminal, one more line is
kept redrawn in place below them, naming what is still running and for how
long — longest first, since that is the one you are looking for:

```console
[ 2/39] ^ ast-grep       updated   4f2a91c0e..8b7d3e1a2
 running 3/39   linux 1m02s  llvm-project 58s  zed 12s
```

That line goes to stderr, and only while stderr is a terminal. So `sourceget
sync > log.txt` still shows it while writing a log with nothing in it but the
report — overwriting in place means nothing in a file, and the escape codes
that do the overwriting are corruption there.

### `sourceget find <query> ...`

Prints absolute paths, one per line. The query **names a directory**, and is
matched exactly: the whole identity, or its trailing segments. `ccloop` and
`loop/ccloop` both name `loop/ccloop`; `oop` and `loop` name nothing. Case is
ignored unless `--case-sensitive`.

**An exact hit wins outright** — nothing merely similar is printed beside it:

```console
$ sourceget find ccloop
/Users/you/code/loop/ccloop
```

When nothing matches exactly, `find` falls back to the looser question and
says so on stderr:

```console
$ sourceget find cclo
/Users/you/code/loop/ccloop
no exact match for 'cclo', fell back to fuzzy
```

Fallback hits are ranked: exact directory name, then a prefix of one, then a
substring of one, then a match elsewhere in the path, then a glob anchored on
the whole identity. Ties are alphabetical. `find '*'` reaches everything
findable through the fallback, since no directory is named `*`.

Several queries can be given at once, and **each is resolved on its own** —
one of them naming a repository says nothing about whether another does, so an
exact hit never cancels the fallback the others needed:

```console
$ sourceget find ccloop ripg nonsense
/Users/you/code/loop/ccloop
/Users/you/code/tools/ripgrep
no exact match for 'ripg', fell back to fuzzy
no match for 'nonsense'
```

A repository named by two queries is printed once. **Every query has to be
answered**: that command exits `1`, because handing back two paths for three
questions and calling it success is how a caller acts on a repository it never
asked about while the one it needed is missing.

| | |
|---|---|
| `-f`, `--fuzzy` | skip the exact stage; the behaviour of every earlier version |
| `--case-sensitive` | match the query literally |
| `-c PATH`, `--config PATH` | use this Registry |

Every hit is checked on disk before it is printed, so a Registry that has gone
stale can only ever cost you an answer — never hand back a path to something
that is not there.

`--json` prints one object instead; see [For AI agents](#for-ai-agents).

### `sourceget list` (or `ls`)

Lists every Tracked and Untracked repository with its absolute path, grouped
by base dir:

```console
$ sourceget list
/Users/you/code
  tracked    ast-grep         /Users/you/code/ast-grep
  untracked  my-side-project  /Users/you/code/my-side-project
  tracked    tools/ripgrep    /Users/you/code/tools/ripgrep  missing
```

It is an inventory rather than a Lookup, so unlike `find` it shows an entry
with nothing on disk too — marked `missing`, which for a Tracked entry just
means not cloned yet. Ignored is never listed. No git is run, so it is
instant. Exit `0` whatever is missing; `2` for an unusable Registry.

| | |
|---|---|
| `--heat` | add commit activity and rank by it, hottest first — see below |
| `--json` | one object: `{"repos": [{name, path, base_dir, class, present}]}`, flat across base dirs |
| `-c PATH`, `--config PATH` | use this Registry |

**`list --heat`** shows which projects are moving, read from each checkout's
local history, and ranks every base dir together, hottest first:

```console
$ sourceget list --heat
heat  7d  30d  last 12 weeks   class      name             path
  41  12   48  │▃▃▄▃▆▄▄▆▇▆██│  tracked    tools/ripgrep    /Users/you/code/tools/ripgrep
   6   0    9  │▆▇█▄▃       │  untracked  my-side-project  /Users/you/code/my-side-project
   -   -    -  -               tracked    ast-grep         /Users/you/code/ast-grep  missing
```

- `7d` and `30d` are commits in the last 7 and 30 days, rolling windows rather
  than calendar ones that would reset every Monday.
- `heat` weighs every commit of the last 90 days by a 14-day half-life and
  sums them: a commit today counts twice what one a fortnight old does, so a
  steady trickle this week outranks a burst three months ago.
- The heatmap is one character a week, oldest first, between two `│`; a
  blank is a week with no commits, and any commit at all is at least `▁`.
  Heights are logarithmic up to the busiest week in the table, so rows
  compare and one busy upstream does not flatten every other row.
- Only the current branch is counted — a followed upstream's feature branches
  would inflate it — and nothing is fetched, so a Tracked repository is as
  fresh as its last `sync`.
- `?` is a checkout whose history git could not read (the reason goes to
  stderr); it is not shown as cold. Missing entries sort last.

Under `--json`, each repository also carries `commits_7d`, `commits_30d`,
`heat` and `weekly` (oldest week first), `null` where unread — only with
`--heat`, so plain `list --json` stays the instant inventory.

### `sourceget scan`

Asks about every repository under any base dir that the Registry does not
know, one at a time:

```
tools/ripgrep  [t]racked / [u]ntracked / [i]gnored / [s]kip?
```

`skip` means *ask again next time*; the other three are permanent. A whole
directory you never want to be asked about goes in `ignored_dirs` by hand —
see [The Registry](#the-registry). Answers are
the letter or the whole word — nothing else, so `i don't know` is not read as
a decision.

**Nothing is written until every question has been answered.** Ctrl-C, or a
closed stdin, leaves the Registry exactly as it was: a half-classified one
would give you no way to tell which answers had been recorded.

**A repository you moved is offered as a move, not as a stranger.** Moving one
directory to another leaves both halves of the drift at once — the old path
stale, the new one unclassified. When one entry and one repository on disk
share an origin, that pair is put to you before any classification question:

```
loop/ccloop -> tools/ccloop   moved? [y]es / [n]o
```

Yes moves the entry, keeping its class and its URL — the same project at a new
address. No leaves the old entry alone and asks about the new repository like
any other. Nothing is guessed: the origin is the proof, never a matching name,
and a URL that does not identify exactly one entry and one repository is passed
over in silence. Ignored keeps no URL, so it is never offered.

The checkout sourceget itself lives in is classified Untracked without asking,
with a notice. The answer is always the same, and asking again on every
machine is noise.

`--json` reports instead of asking, and never touches stdin.

### `sourceget help [COMMAND]`

The same as `--help`. Each command's help states its exit codes and which of
stdout and stderr carries what.

---

## Exit codes

| Code | Meaning |
|---|---|
| `0` | success — synced, every query answered, or nothing left unclassified |
| `1` | `find`: at least one query matched nothing. `list` never exits 1. `scan`: something is still unclassified. `sync`: at least one repository failed. |
| `2` | unusable input: a missing or malformed Registry, an empty query, a pattern matching nothing, or a command line that cannot be parsed |
| `130` | interrupted; `scan` wrote nothing |

`2` never means "no result". That distinction is what lets a script tell *the
answer is no* from *I could not read your Registry*.

---

## The Registry

The Registry is the list of every repository sourceget knows, and the only
source it answers from. It is looked up in this order:

1. `--config PATH`
2. `$SOURCEGET_CONFIG`
3. `~/.sourceget/repos.json`

There is deliberately **no** fallback to a `repos.json` next to the script:
two Registries silently coexisting would mean answering from the wrong one.

```json
{
  "collections": {
    "~/code": {
      "tracked_repos": {
        "ast-grep":                "git@github.com:ast-grep/ast-grep.git",
        "loop/ralph-orchestrator": "git@github.com:mikeyobrien/ralph-orchestrator.git"
      },

      "untracked_repos": {
        "my-side-project":         "git@github.com:me/my-side-project.git"
      },

      "ignored_repos": [
        "temp"
      ],

      "ignored_dirs": [
        "scratch"
      ]
    },

    "~/work": {
      "tracked_repos": {},

      "untracked_repos": {
        "team-service":            "git@github.com:example/team-service.git"
      },

      "ignored_repos": [],

      "ignored_dirs": []
    }
  }
}
```

- `collections` maps each base dir, `~` kept as written, to the classes of
  the repositories under it. Two base dirs that overlap — one inside the
  other — are refused. See
  [ADR-0005](docs/adr/0005-a-registry-holds-several-collections.md).
- The older form, a single `"base_dir": "~/code"` beside the three classes, is
  still read, as one Collection. Whatever next writes the file writes the new
  form; nothing rewrites it just to migrate.
- Keys are paths relative to their base dir. Absolute paths and `..` are
  refused.
- Untracked entries keep a URL too, so `find --json` can report a remote
  without running git for every hit. It is `""` when the checkout has no
  `origin`.
- Ignored is a bare list: a URL for something never synced and never findable
  is noise.
- `ignored_dirs` lists directories the walk does not descend into: nothing
  beneath one is asked about by `scan` or counted as unclassified, which is
  what a scratch area full of throwaway clones needs. It silences questions
  and nothing else — an entry already classified beneath one is still found,
  synced and listed. See
  [ADR-0006](docs/adr/0006-an-ignored-dir-silences-the-walk-only.md).
- A directory appearing in two classes of one Collection, or twice in one
  class, is refused outright rather than resolved silently.
- All three classes, and the Collections themselves, are kept in alphabetical
  order, ignoring case. The order
  is imposed both when the Registry is read and when it is written, so a
  hand-edit that lands an entry in the wrong place fixes itself and `sync`'s
  report order never depends on who typed last.

[`repos.example.json`](repos.example.json) is the same thing as a file you can
copy.

**It lives outside this repository on purpose.** The Registry names your
private projects, and this repository is public — see
[ADR-0002](docs/adr/0002-registry-lives-outside-the-repository.md). One
consequence: it has no version history, so `scan` keeps a single
`repos.json.bak`, re-parses everything it generates before letting it touch
the disk, and swaps the file in atomically.

---

## For AI agents

Every machine-readable mode is non-interactive and never touches stdin.
`list --json` is the whole inventory in the same flat shape as `find --json`'s
hits, with `present` saying whether each one is on disk.

**`sourceget find <query> ... --json`** — exit `0` when every query was
answered, `1` when any matched nothing:

```json
{
  "query": ["ripgrep"],
  "exact": true,
  "count": 1,
  "unmatched": [],
  "matches": [
    {
      "name": "tools/ripgrep",
      "path": "/Users/you/code/tools/ripgrep",
      "base_dir": "/Users/you/code",
      "synced": true,
      "remote": "git@github.com:BurntSushi/ripgrep.git",
      "query": "ripgrep",
      "exact": true
    }
  ]
}
```

`query` is always a list, and every hit says which query found it. `name` is
relative to the hit's `base_dir`: with several Collections the same name can
come back twice, and `base_dir` (or `path`) is what tells them apart. Top-level
`exact` means *every* query was answered exactly; the per-hit `exact` is the
one to read when several were asked, since one flag cannot describe several
answers. `unmatched` lists the queries that found nothing — the same thing the
exit code reports, itemised.

`synced: true` means `sync` pulls over that checkout: treat it as a disposable
reference copy and keep no work there. It reports the consequence rather than
the class name, because the consequence is what matters at the point of use.

`exact: false` means these paths came from the fallback (or from `-f`): the
query named no repository, and what you are looking at merely resembles it.
An agent that needs the repository it asked for, rather than one that looks
like it, checks this field — `--json` is silent on stderr, so the note a human
would see is not there.

**`sourceget scan --json`** — exit `1` while anything is unclassified, `0`
when clean:

```json
{
  "collections": [
    {
      "base_dir": "/Users/you/code",
      "unclassified": ["tools/new-thing", "tools/ccloop"],
      "stale": [{"name": "old-thing", "class": "untracked"},
                {"name": "loop/ccloop", "class": "tracked"}],
      "moved": [{"from": "loop/ccloop", "to": "tools/ccloop",
                 "class": "tracked", "to_base_dir": "/Users/you/code"}]
    }
  ]
}
```

One object per Collection, in the same shape however many there are. A move is
listed under the Collection holding the stale entry; `to_base_dir` says where
the repository turned up, which can be another Collection.

A `stale` entry in class `tracked` is just one not cloned yet; in `untracked`
or `ignored` it is a dead entry.

`moved` pairs up the two halves of the drift when one entry and one repository
on disk share an origin — the repository was given a new address, possibly
under another base dir. It is
advisory: a candidate stays listed as `unclassified` and `stale` as well,
because until someone confirms it, it is both. That also keeps the exit code
honest — a tree whose only drift is an unconfirmed move still exits `1`, and
`sync` would still be looking at an entry it cannot safely clone.

Rules of thumb:

- `find` prints **only** paths on stdout. The fallback note and the "no
  match" note go to stderr, after the paths even when both streams are read
  as one (stdout is flushed first), and are silenced entirely under `--json` —
  read `exact` and `unmatched` instead. There is no count line; count the
  paths.
- Do not run plain `scan` from an agent — it asks questions. Use `--json`.
- `sourceget find X || handle-not-found` is safe: exit `1` is a real answer,
  exit `2` is a broken setup.

---

## Why lookup answers from the Registry

A live walk of the base dirs would be fast and could never go stale, so
answering from a stored list looks like the worse trade. It is about which way
the default points.

A live walk makes lookup a **denylist**: whatever appears under a base dir is
exposed to whoever asks, and your only recourse is to name it Ignored after
the fact. The Registry makes it an **allowlist**: an agent is shown the set of
projects you have vetted, and a checkout nobody has classified yet is not in
it.

The cost is that the Registry can go stale, and a stale one produces a
confident "not found". Two mitigations are part of the deal and are tested:
every command that walks the tree reports what is unclassified, and `find`
verifies each candidate on disk before returning it.

The full reasoning is
[ADR-0001](docs/adr/0001-registry-is-the-only-source-for-lookup.md).

---

## Development

```bash
python3 -m pytest test_sourceget.py -q
```

No dependencies beyond pytest. They build their own registries in
temporary directories and never read the real one.

- [`CONTEXT.md`](CONTEXT.md) — the vocabulary. Terms only, no implementation.
- [`docs/adr/`](docs/adr/) — the structural decisions and why.
- Python 3.9 is the floor (`Path.is_relative_to`); `from __future__ import
  annotations` is what keeps the `str | None` hints working there.

---

## License

MIT — see [LICENSE](LICENSE).

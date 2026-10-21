# sourceget

Keeps a tree of git checkouts in sync, and answers "where does project X live?"
for humans and AI agents. This file is the glossary — terms only, no
implementation.

## Language

### The tree

**Base Dir**:
A root directory under which Repositories live. Each is declared by one
Collection, and the identities of the Repositories beneath it are paths
relative to it. Two Base Dirs never overlap.
_Avoid_: root, workspace, code dir

**Collection**:
A Base Dir together with the classification of the Repositories under it. A
Registry holds one or more; a Repository belongs to exactly one.
_Avoid_: tree, base dirs (each is more than a directory)

**Repository**:
A directory containing `.git`, found by walking a Base Dir, identified by its
Base Dir and its path relative to it — one or more segments, e.g. `rtk` or
`loop/ccloop`. Two Collections may each hold a Repository at the same path.
_Avoid_: project, repo dir, checkout

**Nested Repository**:
Any git checkout inside a Repository. Never discovered, never listed, never
findable. Scanning stops at a Repository, so submodules, git worktrees, and
vendored clones are excluded by one rule without telling them apart — their
content duplicates something already reachable at the top level.
_Avoid_: submodule (too narrow — worktrees and vendored clones are the bulk)

**Intermediate Directory**:
A directory under Base Dir that is not a Repository. It is descended into, and
its name becomes a leading segment of the Repository identities beneath it
(`loop/`, `writing/`).

**Ignored Dir**:
A directory a Collection declares the walk must not descend into. It silences
the questions about what lies beneath, and nothing else: a classified
Repository inside one is still found, synced and listed.
_Avoid_: ignored subtree, excluded dir

### The registry

**Registry**:
The declared classification of every known Repository, and the sole source of
truth for Lookup. A Repository absent from the Registry cannot be found even
when it exists on disk.
_Avoid_: config, repos.json, the list

**Tracked**:
Synced by this tool, and findable. Someone else's project that we follow. A
Tracked Repository is a disposable reference copy: sync pulls over it, so local
edits are lost or block the next sync.
_Avoid_: managed, followed

**Untracked**:
Never synced, but findable. A project whose git operations its owner drives on
their own schedule; the path still has to be discoverable, and the working tree
is theirs to keep.
_Avoid_: excluded, skipped

**Ignored**:
Never synced, never findable. Scratch and temporary checkouts that must not
appear in any result.

**Heat**:
How actively a Repository is being committed to, read from the local history
of its current branch: commits in the last 7 and 30 days, a heat index that
weighs each commit of the last 90 days by a 14-day half-life, and a heatmap of
the last 12 weeks. Only as fresh as the last sync, for a Tracked Repository.
_Avoid_: activity, popularity

### Operations

**Lookup**:
Resolving a name to absolute paths of Repositories. Answers only from the
Registry, and only for paths that exist on disk — an absolute path to something
that is not there is worse than no answer at all.
_Avoid_: search, query

**Exact Match**:
A name that is a Repository's identity, or its trailing segments. `ccloop` and
`loop/ccloop` are both Exact Matches for `loop/ccloop`; `oop` and `loop` are
neither. What a Lookup asks first, and the only kind that can win outright: an
Exact Match suppresses everything merely similar.

**Fuzzy Match**:
A name that appears somewhere in a Repository's identity, or a glob over the
whole of it. The looser question, and never mixed into the same answer as an
Exact Match.

**Fallback**:
A Lookup that found no Exact Match answering with Fuzzy Matches instead. Always
announced, because an unannounced one makes every Lookup fuzzy while calling
itself exact — the same confident wrong answer a stale Registry gives. A
property of one name, not of a whole request: several names asked at once are
several questions, and one of them naming a Repository says nothing about
whether another does.

**Registry Order**:
Alphabetical, ignoring case, in all three classes, in Ignored Dirs and among
Collections. A property of the tool rather than of whoever last edited the
file: it is imposed both when the Registry is read and when it is written.

**Drift**:
Disagreement between the Registry and the disk. Always reported, never repaired
implicitly. A stale Registry is the failure this tool guards against, because a
Lookup answered from one is a confident wrong answer.

**Unclassified Repository**:
Drift in the disk-has-it direction: a Repository on disk absent from all three
classes of its Collection, and not beneath an Ignored Dir. Every command that
walks the tree reports these; only scan resolves them.
_Avoid_: new repo, untracked (that word is taken)

**Stale Entry**:
Drift in the registry-has-it direction: a classified Repository missing from
disk. Normal for a Tracked entry not yet cloned; a dead entry for an Untracked
or Ignored one.

**Relocation**:
Drift in both directions at once: a Stale Entry and an Unclassified Repository
shown to be the same Repository, which has simply been given a new address.
The proof is the origin URL, never the directory name — so a Repository moved
and renamed in one action is still one Relocation, and so is one moved into
another Collection. Unproven is not reported:
the two halves stay ordinary Drift.
_Avoid_: rename (the name need not change), duplicate

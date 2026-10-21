# An Ignored Dir silences the walk, and only the walk

Some directories under a Base Dir are full of checkouts nobody will ever
classify — a scratch area, a vendored mirror. Ignored names one Repository at a
time, so each new one there came back as Unclassified, and `scan` asked about
it again.

A Collection may now list `ignored_dirs`: directories, relative to its Base
Dir, below which the walk does not descend.

## A new field, not an overloaded one

Letting an `ignored_repos` entry that names an Intermediate Directory mean
"everything beneath" was the smaller change, and was rejected. One field would
carry two meanings decided by what happens to be on disk, and once that
directory was gone there would be no telling a dead repository entry from a
dead subtree.

## It answers "don't ask me", not "this does not exist"

An Ignored Dir changes what the walk reports and nothing else:

- Repositories beneath it that are in no class are not Unclassified. Both
  `scan` and `sync`'s drift line go quiet about them, since they share the
  walk.
- Entries beneath it that *are* classified behave exactly as before: found,
  synced, listed. Stale is a question of whether the checkout exists, never
  of whether the walk reached it — and a checkout really gone from beneath an
  Ignored Dir is stale like any other. Refusing such an entry was considered and
  rejected by the owner — the point is to stop the questions, not to reach
  into decisions already made.
- An Ignored Dir that does not exist on disk is not an error and is not
  reported.

## Consequences

- A classified Repository moved *into* an Ignored Dir is not offered as a
  Relocation: its new address is never walked, so its old entry is only
  Stale. Accepted — a move there is a move to where you asked not to look.
- Ignored Dirs keep Registry Order, like the three classes.

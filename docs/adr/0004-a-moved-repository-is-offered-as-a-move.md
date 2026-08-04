# A moved Repository is offered as a move

Moving a checkout from one directory to another used to cost you a duplicate.
The move leaves both halves of the drift at once — the old path a Stale Entry,
the new one an Unclassified Repository — and nothing paired them up. `scan`
asked about the new path as though it were a stranger and recorded a second
entry; `sync` then found the old entry still stale and cloned it back. Two
checkouts of one project, both of them now real, and no sign anything went
wrong.

Nothing there was a bug. Each command did exactly what it promised with the
half it could see. The information needed to do better was already in `Drift`,
unread.

## The proof is the origin

A pair is offered only when one entry and one repository on disk share an
origin URL, normalised the way `check_origin` already normalises one. Not the
directory name: repositories called `docs`, `examples` or `website` are
everywhere, and pairing two of them because a dead entry happened to share a
name would rewrite a path in a file with no version history. The origin also
costs nothing to be generous with — a Repository moved *and* renamed in one
action is still one action, and the URL says so.

Ambiguity produces silence. A URL naming two entries, or matching two
repositories on disk, is passed over and stays ordinary drift. Guessing here
is the one move with no cheap undo.

Ignored is never considered. It is a bare list keeping no URL (ADR-0002's
reasoning: a remote for something never synced and never findable is noise),
so there is no evidence to work from. The cost is small: an Ignored repository
is neither synced nor findable, so a stale entry for one cannot produce the
duplicate checkout this exists to prevent.

## Asked, not applied

`scan` puts the pair to you before any classification question, and moves
nothing until you say yes. Automatic repair was the obvious alternative and
was rejected: "Drift is reported, never repaired implicitly" is the rule the
Registry's whole allowlist story rests on (ADR-0001), and the evidence here,
strong as it is, is still circumstantial — two checkouts of one upstream at
two paths is a thing people do deliberately.

Asking first also keeps the existing all-or-nothing write: the move round is
part of the same pass, so Ctrl-C anywhere in it still leaves the Registry
exactly as it was found.

The answer vocabulary is `y`/`yes`/`n`/`no` and nothing else, for the reason
the classification prompt is equally strict — a permanent decision must not be
read out of the first letter of free text.

## sync refuses rather than repairs

Detection in `scan` alone would have been half a feature, because the order is
not yours to control. Running `sync` first clones the old path back, the entry
stops being stale, and the evidence is destroyed permanently: every later
`scan` sees a perfectly ordinary new repository, and you are back to
maintaining two copies.

So `sync` skips an entry that looks moved, with the reason on the line. This
does not weaken the rule above. It writes nothing and repairs nothing; it
declines to do something probably wrong, which is the one response available
to a command that must not prompt.

## Consequences

- `scan --json` gains `moved`, and a candidate stays listed under
  `unclassified` and `stale` as well. Until it is confirmed it is genuinely
  both, and moving it out of those lists would let a tree whose only drift is
  an unconfirmed move exit 0 — telling an agent it was clean while `sync` was
  still one command away from the duplicate.
- Detection reads the origin of each Unclassified Repository, so it is skipped
  entirely unless some entry is stale *and* carries a URL. Nothing is read for
  a tree with no stale entries, which is the common case.
- A confirmed move carries the class and the URL across. It is the same
  project at a new address; asking you to classify it again would be asking a
  question you have already answered.
- A skipped move in `sync` lands in the existing `skipped` bucket and does not
  affect the exit code, exactly as "not a git repository" does not. Nothing
  failed — a thing that would have been wrong was not done.

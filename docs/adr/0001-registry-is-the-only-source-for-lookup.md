# The Registry is the only source for Lookup

`find` answers from the Registry alone, never from a live walk of Base Dir, even
though a full walk costs about 40ms for 48 repositories and can never be stale.
This is not a performance decision — it is about which way the default points.

A live walk makes Lookup a denylist: whatever appears under Base Dir is exposed
to whoever asks, and the owner's only recourse is to name it Ignored after the
fact. The Registry makes Lookup an allowlist: an agent is shown the set of
projects the owner has vetted, and a checkout nobody has classified yet is not
in it. Tracked and Untracked are both findable — the classification that
matters for Lookup is not "do we sync it" but "has a human said this is a
project worth pointing an agent at".

## Consequences

The Registry can go stale, and a stale Registry produces a confident "not
found". Two mitigations are part of this decision and must not be dropped:

- Every command that walks the tree reports Unclassified Repositories. `sync`
  prints a one-line warning; `scan --json` exits 1 when any exist.
- `find` verifies each candidate exists on disk before returning it, so the
  Registry can only ever cause a false negative, never a false positive path.

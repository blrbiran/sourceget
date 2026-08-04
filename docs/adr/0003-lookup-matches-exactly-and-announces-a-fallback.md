# Lookup matches exactly, and announces a Fallback

`find ccloop` used to return `ccloop`, `ccloop-extra`, `my-ccloop` and
`ccloop-tools/notes`, best guess first. Ranking put the right answer on line
one, so a caller taking the first line was right most of the time — and had no
way to tell the times it was not. That is the shape of a confident wrong
answer, which is the failure ADR-0001 exists to prevent, arriving through a
different door.

Lookup now asks the exact question first: the query names a Repository's
identity or its trailing segments, nothing looser. An Exact Match wins
outright and nothing similar is printed beside it. The whole identity has to
answer as well as the last segment, because `loop/ccloop` is the string
`find --json` prints as `name`, and a name this tool emits must be a name it
accepts.

## Why a Fallback at all

Exact-only was the alternative, and it is the cleaner rule: exit 1 means no,
and `--fuzzy` is right there. It was rejected because the looser question is
genuinely useful — a half-remembered name is the common case at a shell
prompt — and because `find '*'` is a documented contract for agents that
exact-only would have broken.

The Fallback is what makes both true at once, and it costs one thing: the
default mode is no longer answering a single question. That is paid for by
announcing it. A Fallback that said nothing would be a fuzzy default wearing
an exact one's name, which is worse than either rule alone.

`sync` matches by the same two stages. One tool with two matching rules is a
thing nobody can remember; `rank()` takes the mode as an argument so the two
commands cannot drift, the way two implementations of this already had.

## Consequences

- The announcement has to reach every caller. Humans get a line on stderr
  (stdout for `sync`, where the progress report lives); agents get `exact` in
  `find --json`, because `--json` is silent on stderr by design.
- `exact` is false under `--fuzzy` too, even when the query happens to name a
  Repository. The field describes which stage answered, not how good the hit
  looks — a field meaning two things is one an agent will read wrong.
- Falling back is all-or-nothing. Mixing an Exact Match into a Fuzzy result set
  would leave `exact` unable to describe the set at all.
- No hit is not a Fallback: nothing matching either stage still exits 1 with a
  clean stderr, so `sourceget find X || handle-not-found` still reads plainly.

## Amended: several names at once

`find` and `sync` now take more than one name. That narrows the
all-or-nothing bullet above rather than reversing it: **a Fallback is
all-or-nothing per name, and a request may hold several.**

The alternative was to keep one verdict for the whole request, which is what
`sync` already did with several patterns — and it was wrong there. `sync
ccloop nonsense` synced `ccloop`, dropped `nonsense` on the floor and reported
success, because one pattern matching exactly ended the exact stage for all of
them. Asking for three repositories is three questions that happen to share a
command line; one of them naming a Repository is no evidence about the others.

The cost is that `exact` can no longer describe the answer on its own, so it
is joined rather than replaced:

- top-level `exact` now means *every* name was answered exactly, and a name
  that matched nothing counts against it — it was not answered exactly either;
- each hit in `find --json` carries its own `query` and `exact`, which is the
  field to read when several names were asked;
- `unmatched` lists the names that found nothing, and any entry there makes
  `find` exit 1. Two paths for three questions reported as success is the same
  confident wrong answer this ADR exists to prevent, one level up.

`sync` refuses the whole run with exit 2 instead, before touching anything.
The asymmetry is the one already recorded: for `find`, no hit is an answer;
for `sync`, a pattern naming nothing is a broken command line.

The stderr note for an unanswered name is printed only when more than one name
was asked. With one, the exit code has already said it, and the clean stderr
promised in the last bullet above is worth more than a line repeating it.

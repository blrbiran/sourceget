# A Registry holds several Collections

The Registry used to declare one `base_dir`, and every identity was a path
relative to it. Checkouts that live somewhere else — a work tree beside a
personal one — could only be reached by a second Registry, and two Registries
silently coexisting is exactly what ADR-0002 refuses.

So a Registry now holds several **Collections**: a Base Dir together with the
classification of the repositories under it.

```json
{
  "collections": {
    "~/code":  { "tracked_repos": {}, "untracked_repos": {},
                 "ignored_repos": [] },
    "~/work":  { "tracked_repos": {}, "untracked_repos": {},
                 "ignored_repos": [] }
  }
}
```

## Why the key names the Collection, not the directory

`base_dirs` was the obvious name and was rejected: each value is not a
directory but a directory *plus* everything decided about what lives in it.
The path stays a Base Dir, as it always was; the pair is the new thing, and it
gets its own word. Keys keep `~` unexpanded for the reason `base_dir_raw`
always has — a rewrite must not pin the file to one machine.

## The old form is read, and replaced on the next write

A Registry with a single string `base_dir` is still read, as one Collection.
Whatever next writes the file — `scan` recording an answer, `sync` filling a
blank URL — writes the new form, even for a single Collection. The old `repos`
schema exited 2 instead; that was a format nobody could still be holding by
accident, and this one is every Registry in existence.

Nothing rewrites the file just to migrate it. That is Open item 1's decision
in the handoff, unchanged: the file normalises itself when something has a
reason to write it, and `repos.json.bak` keeps the form it was read in.

## Identity is a Collection and a path

Two Collections may each hold a `ripgrep`. A Repository is identified by its
Base Dir together with its path relative to it, and every Lookup asks every
Collection: two exact hits are two answers, printed both. `find --json` keeps
`name` relative, as ADR-0003 and the tests fix it, and gains `base_dir` beside
it — a label like `work:ripgrep` would have broken every caller already
reading `name`.

Overlapping Base Dirs — `~/code` and `~/code/skills` both declared — exit 2.
One directory would have two identities and be walked twice; like a directory
in two classes, that is refused rather than resolved silently.

## A Relocation may cross Collections

ADR-0004 proves a move by the origin URL, and the URL does not care which
Collection a checkout sits in. A repository moved from `~/code/x` to `~/work/x`
is offered as a move like any other, and a confirmed one carries its class and
URL into the new Collection. Keeping Collections apart here would turn the move
back into two unrelated halves of drift, and `sync` would clone the old path
back — the duplicate ADR-0004 exists to prevent.

## Consequences

- `install.sh` writes an empty Registry in the new form, and
  `repos.example.json` shows it.
- `scan --json` has one shape however many Collections there are:
  `{"collections": [{base_dir, unclassified, stale, moved}]}`. A move is
  listed under the Collection holding the stale entry and names its
  `to_base_dir`. This broke the old top-level shape; two shapes chosen by the
  number of Collections would have made every agent tell them apart.
- `scan` names a Repository under its Base Dir as authored, `~/work/x`, when
  there are several Collections, because the answer lands in exactly one.
  `sync`'s progress lines stay bare names regardless, by the owner's choice:
  its report runs in Registry Order Collection by Collection, and the header
  lists the Base Dirs covered.
- Every class, and the "appears twice" refusal, is checked per Collection; a
  directory is still in exactly one class of exactly one Collection.

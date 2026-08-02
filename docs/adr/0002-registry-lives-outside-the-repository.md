# The Registry lives outside this repository

The Registry lives at `~/.sourceget/repos.json` and is git-ignored here; the
repository ships only `repos.example.json`. This looks backwards — a tool's own
config is the most natural thing to version alongside it, and doing so would
give the Registry a change history, which is worth something given that `scan`
rewrites the file automatically.

It is outside because this repository has a public origin
(`github.com/blrbiran/sourceget`, MIT) and the Registry is, by definition,
private. The Untracked class exists to name the projects whose owner drives
them on their own schedule — that is, personal work in progress. Publishing the
Registry publishes that list. A fixed home path also decouples the Registry from
where this repository happens to be cloned, which is what lets an agent in any
directory read it.

## Consequences

- The Registry has no version history. `scan` writes `repos.json.bak` before
  every modification, and re-parses its own output before committing it.
- Config resolution is `--config` > `$SOURCEGET_CONFIG` > `~/.sourceget/repos.json`,
  with **no** fallback to a repository-adjacent `repos.json`. Two registries
  silently coexisting would mean answering Lookups from the wrong one.
- The 39 entries already pushed in this repository's history stay there; the
  history is not rewritten. Only entries added from now on stay private.

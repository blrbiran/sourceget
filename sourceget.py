#!/usr/bin/env python3
"""Sync a tree of git repositories declared in the Registry.

The Registry lives at ~/.sourceget/repos.json, outside this repository and
outside version control; CONTEXT.md defines the vocabulary and docs/adr/
records why. A few hard constraints are repeated inline where they matter,
because breaking them silently regresses the script to a known-bad state.
"""

from __future__ import annotations

import argparse
import fnmatch
import json
import math
import os
import re
import shutil
import signal
import subprocess
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor, TimeoutError as PoolTimeout
from concurrent.futures import as_completed
from dataclasses import dataclass, field
from pathlib import Path

DEFAULT_CONFIG = Path.home() / ".sourceget" / "repos.json"
DEFAULT_JOBS = 8
DEFAULT_TIMEOUT = 600  # hermes-agent alone needs 171s per fetch negotiation
SLOW_SECONDS = 10
REDRAW_SECONDS = 1.0  # the live region's cadence; a sync is a minutes-long job
TIMEOUT_RC = 124  # GNU timeout convention; never becomes the script exit code

# Heat (CONTEXT.md). Rolling windows rather than calendar ones, which would
# drop to zero every Monday and every first of the month.
DAY = 86400
HEAT_HALF_LIFE_DAYS = 14
HEAT_HORIZON_DAYS = 90  # older commits weigh under 1/80 each; not read at all
HEATMAP_WEEKS = 12
BARS = "▁▂▃▄▅▆▇█"

CLONED = "cloned"
UPDATED = "updated"
UP_TO_DATE = "up-to-date"
PLANNED = "planned"
SKIPPED = "skipped"
FAILED = "failed"

SYMBOL = {
    CLONED: "+",
    UPDATED: "^",
    UP_TO_DATE: "=",
    PLANNED: "?",
    SKIPPED: "~",
    FAILED: "x",
}

# Reported in this order; up-to-date is counted but not itemised.
BUCKETS = [CLONED, UPDATED, FAILED, SKIPPED, PLANNED, UP_TO_DATE]


# --------------------------------------------------------------------------
# data types
# --------------------------------------------------------------------------


@dataclass
class Repo:
    index: int  # position in repos.json, used to sort the final report
    dir: str
    remote: str
    base_dir: Path  # of the Collection it belongs to

    @property
    def path(self) -> Path:
        return self.base_dir / self.dir


@dataclass
class Result:
    index: int
    dir: str
    status: str
    path: Path = Path()  # where it lives; the report prints it on failure
    detail: str = ""  # short note shown next to the status word
    step: str = ""  # which git step failed, e.g. "git pull"
    output: str = ""
    seconds: float = 0.0
    warnings: list[str] = field(default_factory=list)

    @property
    def tag(self) -> str:
        """Compact form of `step` for the one-line failure list."""
        words = self.step.replace("git ", "", 1).split()
        return words[0] if words else "?"


@dataclass
class Collection:
    """One Base Dir, and the classification of the Repositories under it.

    Three structures rather than one flat list with a flag, because the
    classes answer different questions: Tracked is synced and findable,
    Untracked is findable only, Ignored is neither. Ignored carries no URL —
    a remote for something never synced and never findable is noise.
    """

    base_dir: Path
    # base_dir as authored, kept so a rewrite does not expand ~ and pin the
    # registry to the machine that happened to run scan first.
    base_dir_raw: str
    tracked: dict[str, str]  # directory relative to base_dir -> remote URL
    untracked: dict[str, str]
    ignored: list[str]
    # Below these the walk does not descend (docs/adr/0006). They silence the
    # questions about what is there, and nothing else.
    ignored_dirs: list[str] = field(default_factory=list)

    def label(self, identity: str, several: bool) -> str:
        """How scan names a Repository to its owner: bare when there is one
        Collection, under its Base Dir as authored when two could share it."""
        if not several:
            return identity
        return f"{self.base_dir_raw.rstrip('/')}/{identity}"


@dataclass
class Registry:
    """Every Collection, in Registry Order of their Base Dirs (docs/adr/0005).

    A Repository is identified by its Collection and its path relative to the
    Base Dir, so two Collections may each hold one at the same path.
    """

    collections: list[Collection]


@dataclass
class Options:
    prefer: str | None
    timeout: int
    dry_run: bool
    # Entries that look like they moved: old path -> where it turned up.
    moved: dict[Path, str] = field(default_factory=dict)


# --------------------------------------------------------------------------
# remote URL handling
# --------------------------------------------------------------------------

_SSH_RE = re.compile(r"^ssh://(?:([^@/]+)@)?([^/]+)/(.*)$")
_HTTP_RE = re.compile(r"^https?://(?:([^@/]+)@)?([^/]+)/(.*)$")
# scp-like MUST stay last: its pattern also matches "https://host/path"
# (host -> "https", path -> "//host/path").
_SCP_RE = re.compile(r"^(?:([^@]+)@)?([^:/]+):(.+)$")


def split_remote(url: str) -> tuple[str | None, str | None, str | None]:
    """Split a remote URL into (user, host, path).

    Returns three Nones for anything unrecognised (a local filesystem path,
    for instance); callers treat that as "not convertible, use as-is".
    """
    if not url:
        return None, None, None
    for pattern in (_SSH_RE, _HTTP_RE, _SCP_RE):
        m = pattern.match(url)
        if m:
            user, host, path = m.group(1), m.group(2), m.group(3)
            return user, host, path.lstrip("/")
    return None, None, None


def has_explicit_port(host: str) -> bool:
    return bool(re.search(r":\d+$", host))


def resolve_url(url: str, prefer: str | None) -> str:
    """Convert a remote URL to the preferred protocol.

    prefer=None means "use whatever the config says", which is the default.
    """
    if not prefer:
        return url
    user, host, path = split_remote(url)
    if not host or not path:
        return url
    # scp-like syntax has no place to express a port, so converting would
    # silently drop it. Leave such URLs alone.
    if has_explicit_port(host):
        return url
    if prefer == "ssh":
        # Keep a non-default user: org-14957082@github.com is a GitHub
        # deploy-key identity, rewriting it to git@ breaks the connection.
        return f"{user or 'git'}@{host}:{path}"
    return f"https://{host}/{path}"


def normalize_remote(url: str) -> str:
    """Normalise to lowercase host/path, for identity comparison only."""
    _, host, path = split_remote(url)
    if not host or path is None:
        return url.strip().lower()
    path = path.rstrip("/")
    if path.endswith(".git"):
        path = path[:-4]
    return f"{host.lower()}/{path.lower()}"


# --------------------------------------------------------------------------
# configuration
# --------------------------------------------------------------------------


def die(msg: str) -> "typing.NoReturn":  # noqa: F821
    print(f"error: {msg}", file=sys.stderr)
    sys.exit(2)


def no_dup_keys(pairs: list[tuple[str, object]]) -> dict:
    """object_pairs_hook that rejects duplicate keys.

    json's default is to silently keep the last one, which would make a
    typo'd duplicate directory name drop a repo out of the sync with no
    trace at all.
    """
    seen = set()
    for key, _ in pairs:
        if key in seen:
            raise ValueError(f"duplicate key {key!r}")
        seen.add(key)
    return dict(pairs)


INIT_HINT = """\
create one, then run 'sourceget scan':

mkdir -p ~/.sourceget && cat > ~/.sourceget/repos.json <<'JSON'
{
  "collections": {
    "~/code": {
      "tracked_repos": {},
      "untracked_repos": {},
      "ignored_repos": [],
      "ignored_dirs": []
    }
  }
}
JSON"""


def resolve_config_path(explicit: Path | None) -> Path:
    """--config > $SOURCEGET_CONFIG > ~/.sourceget/repos.json.

    Deliberately no fallback to a repository-adjacent repos.json: two
    registries silently coexisting would answer Lookups from the wrong one
    (docs/adr/0002).
    """
    if explicit is not None:
        return Path(explicit).expanduser()
    env = os.environ.get("SOURCEGET_CONFIG", "").strip()
    if env:
        return Path(env).expanduser()
    return DEFAULT_CONFIG


def check_dir(key: object, class_key: str, i: int, path: Path) -> None:
    """A Repository identity is a relative path inside Base Dir, nothing else.

    An absolute or escaping key would make Lookup hand out a path outside the
    tree the owner vetted.
    """
    if not isinstance(key, str) or not key.strip():
        die(f"{path}: empty directory at position {i + 1} in '{class_key}'")
    p = Path(key)
    if p.is_absolute() or ".." in p.parts:
        die(f"{path}: {key!r} in '{class_key}' must be a relative path "
            f"inside base_dir")


def sort_key(identity: str) -> tuple[str, str]:
    """How the Registry orders every class, on the way in and on the way out.

    Case-insensitive, because everything else in this tool already is and the
    registry is a file its owner reads: codepoint order would strand the
    entries carrying capitals above the rest, away from their alphabetical
    neighbours. The raw identity breaks ties so two spellings of one name have
    a fixed order rather than whichever the dictionary happened to hold.
    """
    return identity.lower(), identity


def repo_map(cfg: dict, class_key: str, path: Path) -> dict[str, str]:
    raw = cfg.get(class_key, {})
    if not isinstance(raw, dict):
        die(f"{path}: '{class_key}' must be an object of directory -> remote URL")
    out: dict[str, str] = {}
    for i, (key, value) in enumerate(raw.items()):
        check_dir(key, class_key, i, path)
        if value is None:
            value = ""
        if not isinstance(value, str):
            die(f"{path}: remote URL for {key!r} in '{class_key}' must be a "
                f"string or empty")
        out[key] = value.strip()
    return {key: out[key] for key in sorted(out, key=sort_key)}


def repo_list(cfg: dict, class_key: str, path: Path) -> list[str]:
    raw = cfg.get(class_key, [])
    if not isinstance(raw, list):
        die(f"{path}: '{class_key}' must be a list of directories")
    for i, key in enumerate(raw):
        check_dir(key, class_key, i, path)
    return sorted(raw, key=sort_key)


CLASS_KEYS = ("tracked_repos", "untracked_repos", "ignored_repos")


def load_collection(base_raw: object, cfg: object, path: Path) -> Collection:
    if not isinstance(base_raw, str) or not base_raw.strip():
        die(f"{path}: a base dir must be a non-empty string")
    if not isinstance(cfg, dict):
        die(f"{path}: the collection at {base_raw!r} must be an object")
    if "repos" in cfg:
        # Reading an old-schema file under the new one would produce an empty
        # registry that answers every Lookup "not found" — a confident wrong
        # answer, which is the failure this tool exists to prevent.
        die(f"{path}: 'repos' is the old single-list schema. The registry now "
            f"splits into 'tracked_repos', 'untracked_repos' and "
            f"'ignored_repos'; see repos.example.json.")

    collection = Collection(
        base_dir=Path(os.path.expanduser(base_raw)).resolve(),
        base_dir_raw=base_raw,
        tracked=repo_map(cfg, "tracked_repos", path),
        untracked=repo_map(cfg, "untracked_repos", path),
        ignored=repo_list(cfg, "ignored_repos", path),
        ignored_dirs=repo_list(cfg, "ignored_dirs", path),
    )
    if len(set(collection.ignored_dirs)) != len(collection.ignored_dirs):
        die(f"{path}: a directory appears twice in 'ignored_dirs'")

    # One directory in two classes gives contradictory answers to "sync it?"
    # and "find it?". Refusing the file beats picking one silently.
    seen: dict[str, str] = {}
    for class_key, dirs in (
        ("tracked_repos", collection.tracked),
        ("untracked_repos", collection.untracked),
        ("ignored_repos", collection.ignored),
    ):
        for key in dirs:
            if key in seen:
                if seen[key] == class_key:
                    die(f"{path}: {key!r} appears twice in '{class_key}'")
                die(f"{path}: {key!r} is in both '{seen[key]}' and "
                    f"'{class_key}'")
            seen[key] = class_key
    return collection


def load_registry(path: Path) -> Registry:
    try:
        raw = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        die(f"no registry at {path}\n\n{INIT_HINT}")
    except OSError as exc:
        die(f"cannot read {path}: {exc}")
    try:
        cfg = json.loads(raw, object_pairs_hook=no_dup_keys)
    except ValueError as exc:
        die(f"invalid JSON in {path}: {exc}")

    if not isinstance(cfg, dict):
        die(f"{path}: top level must be an object")

    if "collections" in cfg:
        stray = [key for key in ("base_dir", "repos", *CLASS_KEYS,
                                 "ignored_dirs") if key in cfg]
        if stray:
            # Two places to put an entry means two answers to where it is.
            die(f"{path}: {', '.join(repr(k) for k in stray)} belong inside a "
                f"collection, not beside 'collections'")
        raw_collections = cfg["collections"]
        if not isinstance(raw_collections, dict) or not raw_collections:
            die(f"{path}: 'collections' must be an object of base dir -> "
                f"collection, naming at least one")
        collections = [load_collection(base, body, path)
                       for base, body in raw_collections.items()]
    else:
        # The single-base_dir form every Registry was written in before
        # docs/adr/0005. Still read, as one Collection; the next write
        # replaces it with the new form.
        base_raw = cfg.get("base_dir")
        if not isinstance(base_raw, str) or not base_raw.strip():
            die(f"{path}: 'base_dir' must be a non-empty string, or "
                f"'collections' an object of them")
        collections = [load_collection(base_raw, cfg, path)]

    collections.sort(key=lambda c: sort_key(c.base_dir_raw))
    # Overlapping Base Dirs would give one directory two identities and walk
    # it twice. Refused like a directory in two classes, not resolved.
    for i, outer in enumerate(collections):
        for inner in collections[i + 1:]:
            for a, b in ((outer, inner), (inner, outer)):
                if b.base_dir.is_relative_to(a.base_dir):
                    die(f"{path}: base dir {b.base_dir_raw!r} lies inside "
                        f"{a.base_dir_raw!r}; collections must not overlap")
    return Registry(collections=collections)


# --------------------------------------------------------------------------
# matching a query against a Repository identity
# --------------------------------------------------------------------------

# The exact stage. Naming the whole identity outranks naming its last
# segments, because a query that spelled one candidate out in full has already
# said which one it meant.
RANK_IDENTITY, RANK_SEGMENT = range(2)

# The fuzzy stage, ranked best first. The basename outranks the rest of the
# path because an agent asking for "ccloop" wants the project of that name,
# not the unrelated one that merely sits under a directory called ccloop. A
# glob ranks last: it is the deliberate query, so it needs no help winning.
RANK_EXACT, RANK_PREFIX, RANK_SUBSTRING, RANK_PATH, RANK_GLOB = range(5)


def rank(query: str, identity: str, *, fuzzy: bool = False,
         case_sensitive: bool = False) -> tuple[int, str] | None:
    """Sort key for one candidate, or None when the query does not match.

    Two stages, never mixed in one result set, so the two level scales above
    do not have to share a numbering.

    Exact (the default) means the directory name, whole: the identity itself,
    or its trailing segments. `ccloop` and `loop/ccloop` both name
    `loop/ccloop`; `oop` and `loop` name nothing. The whole identity has to
    answer because that string is what find --json prints as `name`, and a
    name this tool emits must be a name it accepts.

    Fuzzy is the older, looser question, reached with --fuzzy or by falling
    back: substring of the basename, then of the path, then a glob anchored on
    the whole identity, which is what sync's matching has always done.

    Case-insensitive unless asked otherwise: several directories in a tree
    carry capitals and an agent will type them lowercase. fnmatchcase on
    already-folded strings rather than fnmatch, whose own case folding is
    platform-dependent (it folds on Windows and not on macOS).
    """
    fold = (lambda s: s) if case_sensitive else str.lower
    query = fold(query)
    identity = fold(identity)
    # Ties alphabetical: two projects of the same name under different parents
    # have no reason to prefer one, and a stable order beats dictionary order.
    tie = identity.lower()

    if not fuzzy:
        if identity == query:
            return RANK_IDENTITY, tie
        if query and identity.endswith("/" + query):
            return RANK_SEGMENT, tie
        return None

    base = identity.rsplit("/", 1)[-1]
    if base == query:
        level = RANK_EXACT
    elif base.startswith(query):
        level = RANK_PREFIX
    elif query in base:
        level = RANK_SUBSTRING
    elif query in identity:
        level = RANK_PATH
    elif fnmatch.fnmatchcase(identity, query):
        level = RANK_GLOB
    else:
        return None
    return level, tie


def match(query: str, identity: str, *, fuzzy: bool = False,
          case_sensitive: bool = False) -> bool:
    """Whether a query selects a Repository at all.

    sync only filters and find also ranks, but both ask the same question, so
    they ask it of one function. Two implementations had already diverged
    once: `sync ecc` matched nothing while the directory ECC sat on disk.
    """
    return rank(query, identity, fuzzy=fuzzy,
                case_sensitive=case_sensitive) is not None


@dataclass
class Drift:
    """Where the Registry and the disk disagree. Reported, never repaired
    implicitly: a Lookup answered from a stale Registry is a confident wrong
    answer, and only scan is allowed to resolve one."""

    unclassified: list[str]  # on disk, in no class
    stale: list[str]  # classified, nothing on disk


def walk_error(exc: OSError) -> None:
    # An unreadable directory must not look like an empty one; that would
    # silently drop repositories out of the drift report.
    print(f"warning: cannot read {exc.filename}: {exc}", file=sys.stderr)


def walk_repositories(base_dir: Path, ignored_dirs=()) -> list[str]:
    """Every Repository under Base Dir, as identities relative to it.

    Descending stops at a Repository, so Nested Repositories — submodules, git
    worktrees, vendored clones — are excluded by one rule without telling them
    apart: their content duplicates something already reachable at the top
    level. Base Dir itself is never a Repository; an identity has at least one
    segment.

    Symlinks are not followed: the same checkout under two identities would be
    reported twice, and a link back up the tree would loop.

    An Ignored Dir is not descended into, and is not reported even when it is
    a Repository itself: it says "do not ask me about anything here". What is
    classified beneath one is untouched, since nothing else reads this walk to
    decide what exists (docs/adr/0006).
    """
    skip = set(ignored_dirs)
    found: list[str] = []
    for root, dirnames, _ in os.walk(base_dir, onerror=walk_error):
        path = Path(root)
        if path == base_dir:
            dirnames.sort()
            continue
        if path.relative_to(base_dir).as_posix() in skip:
            dirnames[:] = []
            continue
        if (path / ".git").exists():  # a worktree's .git is a file
            found.append(path.relative_to(base_dir).as_posix())
            dirnames[:] = []  # stop descending
            continue
        dirnames.sort()  # scan asks about these one at a time; keep it stable
    return sorted(found)


TRACKED, UNTRACKED, IGNORED, SKIP = "tracked", "untracked", "ignored", "skip"

# Both spellings, and nothing else. A permanent decision must not be read out
# of the first letter of free text: "i don't know" is not an answer of Ignored.
CHOICES = {
    "t": TRACKED, "tracked": TRACKED,
    "u": UNTRACKED, "untracked": UNTRACKED,
    "i": IGNORED, "ignored": IGNORED,
    "s": SKIP, "skip": SKIP,
}


def registry_class(collection: Collection, identity: str) -> str:
    if identity in collection.tracked:
        return TRACKED
    if identity in collection.untracked:
        return UNTRACKED
    return IGNORED


def self_identity(base_dir: Path, script: Path | None = None) -> str | None:
    """The Repository holding the running script, if it is under Base Dir.

    Resolving first is what makes this work when sourceget is invoked through
    ~/.local/bin/sourceget: the symlink is followed to the real file, which
    lives inside Base Dir.
    """
    here = (script or Path(__file__)).resolve().parent
    for candidate in [here, *here.parents]:
        if candidate == base_dir or not candidate.is_relative_to(base_dir):
            return None
        if (candidate / ".git").exists():
            return candidate.relative_to(base_dir).as_posix()
    return None


def ask(label: str) -> str:
    while True:
        try:
            answer = input(
                f"{label}  [t]racked / [u]ntracked / [i]gnored / [s]kip? ")
        except EOFError:
            # No stdin. Same outcome as Ctrl-C: nothing is written.
            raise KeyboardInterrupt
        choice = CHOICES.get(answer.strip().lower())
        if choice:
            return choice
        print("  answer t, u, i or s")


# Both spellings and nothing else, for the same reason the classification
# prompt is that strict: rewriting a path is permanent, and "yeah, probably"
# must not be read as consent out of its first letter.
MOVED_CHOICES = {"y": True, "yes": True, "n": False, "no": False}


def ask_moved(move: Relocation, several: bool) -> bool:
    while True:
        try:
            answer = input(f"{move.source.label(move.old, several)} -> "
                           f"{move.target.label(move.new, several)}   "
                           f"moved? [y]es / [n]o ")
        except EOFError:
            # No stdin. Same outcome as Ctrl-C: nothing is written.
            raise KeyboardInterrupt
        choice = MOVED_CHOICES.get(answer.strip().lower())
        if choice is not None:
            return choice
        print("  answer y or n")


def report_drift(drifts: list[tuple[Collection, Drift]]) -> None:
    """One line, never a prompt, summed over every Collection.

    sync runs unattended, so it says what it saw and moves on; only scan
    resolves drift, and nothing is ever repaired implicitly.
    """
    unclassified = sum(len(d.unclassified) for _, d in drifts)
    stale = sum(len(d.stale) for _, d in drifts)
    parts = []
    if unclassified:
        parts.append(f"{unclassified} unclassified")
    if stale:
        parts.append(f"{stale} stale")
    if parts:
        print(f"drift: {', '.join(parts)} - run 'sourceget scan' to review")


def find_drift(collection: Collection, on_disk: list[str]) -> Drift:
    classified = (set(collection.tracked) | set(collection.untracked)
                  | set(collection.ignored))
    present = set(on_disk)
    # The walk never reaches inside an Ignored Dir, so absence from it proves
    # nothing there; an entry beneath one is stale only if it is really gone.
    unwalked = {d for d in collection.tracked.keys() | collection.untracked.keys()
                | set(collection.ignored)
                if beneath(d, collection.ignored_dirs)
                and (collection.base_dir / d / ".git").exists()}
    return Drift(
        unclassified=[d for d in on_disk if d not in classified],
        stale=[d for d in list(collection.tracked) + list(collection.untracked)
               + list(collection.ignored) if d not in present | unwalked],
    )


def beneath(identity: str, ignored_dirs: list[str]) -> bool:
    return any(identity == d or identity.startswith(d + "/")
               for d in ignored_dirs)


def registry_drift(registry: Registry) -> list[tuple[Collection, Drift]]:
    return [(c, find_drift(c, walk_repositories(c.base_dir, c.ignored_dirs)))
            for c in registry.collections]


@dataclass
class Relocation:
    """One Repository found at a new address: a Stale Entry and an
    Unclassified Repository shown to be the same thing.

    Drift in both directions at once. Reported like any other drift and never
    repaired without being asked, but worth telling apart, because the two
    halves left unpaired cost more than either alone: scan records the new
    path as a second entry and sync clones the old one back, so the tree ends
    up carrying two checkouts of one project.
    """

    old: str  # the Stale Entry
    new: str  # the Unclassified Repository
    cls: str  # tracked or untracked; it travels with the repository
    remote: str
    source: Collection  # holding the Stale Entry
    target: Collection  # where the repository turned up; may be another one


def find_relocations(drifts: list[tuple[Collection, Drift]],
                     timeout: int = DEFAULT_TIMEOUT) -> list[Relocation]:
    """Pair up the two halves of the drift, on the evidence of the origin.

    The origin URL is the proof, normalised the way check_origin normalises
    it, so the directory name is free to change: moving and renaming in one
    breath is still one action. A matching name alone was rejected as
    evidence - unrelated repositories called docs or examples are common, and
    the price of a wrong pairing is a rewritten path in a file with no version
    history.

    A URL has to identify exactly one entry and exactly one repository on disk
    for the pair to be offered. Anything ambiguous is passed over in silence,
    which leaves it reported as ordinary drift.

    Ignored is never considered: it is a bare list, keeping no URL, so there
    is nothing to match on. That costs little - an Ignored repository is
    neither synced nor findable, so a stale entry for one cannot produce the
    duplicate checkout this exists to prevent.

    Pairs are looked for across Collections too (docs/adr/0005): the origin
    does not care which Base Dir a checkout sits under, and a move between two
    left unpaired would be cloned back like any other.
    """
    stale_by_url: dict[str, list[tuple[Collection, str]]] = {}
    for collection, drift in drifts:
        for name in drift.stale:
            cls = registry_class(collection, name)
            if cls == IGNORED:
                continue
            entries = collection.tracked if cls == TRACKED else collection.untracked
            if entries[name]:
                stale_by_url.setdefault(normalize_remote(entries[name]),
                                        []).append((collection, name))
    if not stale_by_url:
        # No entry to move anything to. Worth checking first: what follows
        # runs a git command per unclassified repository.
        return []

    disk_by_url: dict[str, list[tuple[Collection, str]]] = {}
    for collection, drift in drifts:
        for name in drift.unclassified:
            url = read_origin(collection.base_dir / name, timeout)
            if url:
                disk_by_url.setdefault(normalize_remote(url),
                                       []).append((collection, name))

    moves = []
    for url, olds in stale_by_url.items():
        news = disk_by_url.get(url, [])
        if len(olds) != 1 or len(news) != 1:
            continue
        (source, old), (target, new) = olds[0], news[0]
        cls = registry_class(source, old)
        entries = source.tracked if cls == TRACKED else source.untracked
        moves.append(Relocation(old=old, new=new, cls=cls, remote=entries[old],
                                source=source, target=target))
    moves.sort(key=lambda move: (sort_key(move.source.base_dir_raw),
                                 sort_key(move.old)))
    return moves


@dataclass
class Match:
    name: str  # the Repository identity, relative to base_dir
    path: Path  # absolute, and verified to exist
    base_dir: Path
    synced: bool
    remote: str
    key: tuple[int, str]  # from rank(), used to order the hits
    query: str = ""  # which query found it; several may be asked at once
    exact: bool = False  # whether that query was answered without falling back


def collect(registry: Registry, query: str, *, fuzzy: bool,
            case_sensitive: bool) -> list[Match]:
    """Every findable Repository matching the query at one stage, best first.

    Answers from the Registry alone, never from a walk of Base Dir: that makes
    Lookup an allowlist of what the owner has vetted rather than a denylist of
    whatever happens to sit under Base Dir (docs/adr/0001). Tracked and
    Untracked are both findable; Ignored never is.

    Each candidate is checked on disk, because a Registry can go stale. A
    Repository is a directory, so a leftover file of the same name does not
    count. The Registry can then only ever cost an answer, never produce a
    path to something that is not there.

    Every Collection is asked (docs/adr/0005), so the same identity in two of
    them is two answers.
    """
    found: list[Match] = []
    for collection in registry.collections:
        for entries, synced in ((collection.tracked, True),
                                (collection.untracked, False)):
            for identity, remote in entries.items():
                key = rank(query, identity, fuzzy=fuzzy,
                           case_sensitive=case_sensitive)
                if key is None:
                    continue
                path = collection.base_dir / identity
                if not path.is_dir():
                    continue
                found.append(Match(name=identity, path=path,
                                   base_dir=collection.base_dir, synced=synced,
                                   remote=remote, key=key))
    found.sort(key=lambda m: (m.key, str(m.path)))
    return found


def find_repos(registry: Registry, query: str, *, fuzzy: bool = False,
               case_sensitive: bool = False) -> tuple[list[Match], bool]:
    """The hits, and whether they are the exact ones.

    Exact first, and an exact hit wins outright: `find ccloop` returning
    ccloop-extra alongside the answer is how a caller taking the first line
    gets lucky rather than gets it right.

    Falling back is all-or-nothing, so the flag describes the whole set. Under
    --fuzzy the exact stage never runs and the answer is never the exact one,
    even when a query happens to name a Repository.
    """
    if not fuzzy:
        exact = collect(registry, query, fuzzy=False, case_sensitive=case_sensitive)
        if exact:
            return exact, True
    return collect(registry, query, fuzzy=True,
                   case_sensitive=case_sensitive), False


def find_all(registry: Registry, queries: list[str], *, fuzzy: bool = False,
             case_sensitive: bool = False
             ) -> tuple[list[Match], list[str], list[str]]:
    """Several queries at once: the hits, what matched nothing, what fell back.

    Each query is resolved on its own. Asking for three repositories is three
    questions that happen to share a command line, and one of them naming a
    repository says nothing about whether another does - resolving them
    together would let one exact hit suppress the fallback the others needed,
    and drop them from the answer without a word.

    A repository named by two queries is printed once, credited to the query
    that found it best: an exact answer outranks a fallback, then the rank
    within the stage, then the earlier query. The stage has to be compared
    first because rank levels are numbered per stage and mean nothing across
    the two.
    """
    owner: dict[Path, tuple[tuple, Match]] = {}
    unmatched: list[str] = []
    fell_back: list[str] = []
    for order, query in enumerate(queries):
        matches, exact = find_repos(registry, query, fuzzy=fuzzy,
                                    case_sensitive=case_sensitive)
        if not matches:
            unmatched.append(query)
            continue
        if not exact and not fuzzy:
            fell_back.append(query)
        for hit in matches:
            hit.query, hit.exact = query, exact
            claim = (0 if exact else 1, hit.key, order)
            if hit.path not in owner or claim < owner[hit.path][0]:
                owner[hit.path] = (claim, hit)
    # Grouped by the order the queries were written, best first within a
    # group: the caller asked in an order, and reading the answer back
    # against the question is easier than reading it against a global rank.
    ranked = sorted(owner.values(), key=lambda pair: (pair[0][2], pair[0][1]))
    return [hit for _, hit in ranked], unmatched, fell_back


def select(repos: list[Repo], patterns: list[str], *, fuzzy: bool = False,
           case_sensitive: bool = False
           ) -> tuple[list[Repo], list[str], list[str]]:
    """The repositories a sync should touch, what matched nothing, and what
    fell back.

    Same two stages as find, resolved the same way - per pattern - so one rule
    covers both commands: `sync ccloop` syncs ccloop, and `sync loop` still
    pulls all of loop/ because no repository is named `loop` and the fallback
    catches it. Resolving the patterns together instead used to let one exact
    hit answer for all of them, so `sync ccloop nonsense` synced ccloop and
    said nothing at all about nonsense.

    Registry order is kept: the report reads in the same order however the
    patterns were typed.
    """
    if not patterns:
        return repos, [], []
    chosen: set[str] = set()
    unmatched: list[str] = []
    fell_back: list[str] = []
    for pattern in patterns:
        hits = []
        if not fuzzy:
            hits = [r for r in repos
                    if match(pattern, r.dir, case_sensitive=case_sensitive)]
        if not hits:
            hits = [r for r in repos
                    if match(pattern, r.dir, fuzzy=True,
                             case_sensitive=case_sensitive)]
            if hits and not fuzzy:
                fell_back.append(pattern)
        if not hits:
            unmatched.append(pattern)
            continue
        chosen.update(r.dir for r in hits)
    return [r for r in repos if r.dir in chosen], unmatched, fell_back


def jstr(value: str) -> str:
    """One JSON string. ensure_ascii=False: the registry is a file its owner
    reads, and \\u6587\\u6863 helps nobody."""
    return json.dumps(value, ensure_ascii=False)


def dump_map(class_key: str, entries: dict[str, str], comma: bool) -> list[str]:
    tail = "," if comma else ""
    if not entries:
        return [f"  {jstr(class_key)}: {{}}{tail}"]
    width = max(len(jstr(key)) for key in entries) + 1  # + the colon
    lines = [f"  {jstr(class_key)}: {{"]
    keys = sorted(entries, key=sort_key)
    last = len(keys) - 1
    for i, key in enumerate(keys):
        label = jstr(key) + ":"
        lines.append(f"    {label:<{width}} {jstr(entries[key])}"
                     f"{',' if i < last else ''}")
    lines.append(f"  }}{tail}")
    return lines


def dump_list(class_key: str, entries: list[str], comma: bool) -> list[str]:
    tail = "," if comma else ""
    if not entries:
        return [f"  {jstr(class_key)}: []{tail}"]
    lines = [f"  {jstr(class_key)}: ["]
    entries = sorted(entries, key=sort_key)
    last = len(entries) - 1
    for i, key in enumerate(entries):
        lines.append(f"    {jstr(key)}{',' if i < last else ''}")
    lines.append(f"  ]{tail}")
    return lines


def dump_registry(registry: Registry) -> str:
    """Render a Registry as the JSON text that goes on disk.

    Column alignment is regenerated rather than preserved. The hand-maintained
    alignment this replaces had already drifted in several entries, and a
    writer that has to protect it cannot express "insert a key" or "create a
    missing list" — which is exactly what scan needs.

    Always the Collections form, even for one, and whatever form was read
    (docs/adr/0005): the single-base_dir form is replaced by the first write
    that has a reason to happen.
    """
    lines = ["{", f"  {jstr('collections')}: {{"]
    last = len(registry.collections) - 1
    for i, collection in enumerate(registry.collections):
        body = (dump_map("tracked_repos", collection.tracked, comma=True) + [""]
                + dump_map("untracked_repos", collection.untracked, comma=True)
                + [""]
                + dump_list("ignored_repos", collection.ignored, comma=True)
                + [""]
                + dump_list("ignored_dirs", collection.ignored_dirs,
                            comma=False))
        lines.append(f"    {jstr(collection.base_dir_raw)}: {{")
        lines += [f"    {line}" if line else "" for line in body]
        lines.append(f"    }}{',' if i < last else ''}")
        if i < last:
            lines.append("")
    lines += ["  }", "}"]
    return "\n".join(lines) + "\n"


def expected_json(registry: Registry) -> dict:
    """What dump_registry's text has to parse back to."""
    return {"collections": {
        c.base_dir_raw: {
            "tracked_repos": c.tracked,
            "untracked_repos": c.untracked,
            # scan appends its answers, so the in-memory list is the one thing
            # here that is not sorted yet. Comparing against the sorted form
            # is what keeps this a round-trip check rather than an order check.
            "ignored_repos": sorted(c.ignored, key=sort_key),
            "ignored_dirs": sorted(c.ignored_dirs, key=sort_key),
        }
        for c in registry.collections
    }}


def write_registry(path: Path, registry: Registry) -> None:
    """Write the Registry out, keeping one backup and checking its own output.

    Raises (OSError, ValueError) instead of warning: the caller has either
    just spent the owner's attention answering scan's questions or discovered
    something worth keeping, and a write that quietly did not happen is only
    noticed much later, when the registry answers a Lookup wrong.
    """
    text = dump_registry(registry)

    # The registry has no version history (docs/adr/0002), so the generated
    # text has to prove itself before it is allowed to replace the old one.
    # This guard already caught a real formatter bug during the migration.
    parsed = json.loads(text, object_pairs_hook=no_dup_keys)
    if parsed != expected_json(registry):
        raise ValueError(f"generated registry does not round-trip: {path}")
    # Alphabetical order is a promise the Registry makes, so the writer has to
    # prove its own output keeps it, to the same standard as the JSON itself.
    bases = list(parsed["collections"])
    if bases != sorted(bases, key=sort_key):
        raise ValueError("generated registry did not sort 'collections'")
    for body in parsed["collections"].values():
        for class_key in (*CLASS_KEYS, "ignored_dirs"):
            keys = list(body[class_key])
            if keys != sorted(keys, key=sort_key):
                raise ValueError(f"generated registry did not sort '{class_key}'")

    if path.exists():
        shutil.copy2(path, path.with_name(path.name + ".bak"))
    # Replace rather than truncate-and-write: a crash halfway through would
    # otherwise leave a registry that is neither the old one nor the new one.
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(text, encoding="utf-8")
    os.replace(tmp, path)


# --------------------------------------------------------------------------
# git plumbing
# --------------------------------------------------------------------------


def git_env() -> dict[str, str]:
    env = os.environ.copy()
    # git's own credential prompt...
    env.setdefault("GIT_TERMINAL_PROMPT", "0")
    # ...does not cover ssh, which asks for passphrases and host keys on its
    # own path. BatchMode=yes turns any interaction into an immediate failure.
    env.setdefault("GIT_SSH_COMMAND", "ssh -o BatchMode=yes -o ConnectTimeout=20")
    return env


def run_git(args: list[str], cwd: Path | None, timeout: int) -> tuple[int, str]:
    """Run one git command and return (returncode, combined output).

    Popen + killpg rather than subprocess.run(timeout=): git spawns ssh /
    git-remote-https grandchildren that inherit our stdout pipe. Killing only
    git leaves the pipe open and the timeout cleanup blocks forever on EOF.
    """
    cmd = ["git"] + args
    try:
        proc = subprocess.Popen(
            cmd,
            cwd=str(cwd) if cwd else None,
            stdin=subprocess.DEVNULL,  # never let a child ask us a question
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            env=git_env(),
            start_new_session=True,  # own process group, so killpg works
            text=True,
            errors="replace",
        )
    except OSError as exc:
        return 1, f"failed to run {' '.join(cmd)}: {exc}"

    try:
        out, _ = proc.communicate(timeout=timeout)
        return proc.returncode, out or ""
    except subprocess.TimeoutExpired:
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except OSError:
            proc.kill()
        try:
            proc.communicate(timeout=30)
        except subprocess.TimeoutExpired:
            pass
        return TIMEOUT_RC, f"timed out after {timeout}s: {' '.join(cmd)}"


def head_commit(path: Path, timeout: int) -> str:
    rc, out = run_git(["-C", str(path), "rev-parse", "HEAD"], None, timeout)
    return out.strip() if rc == 0 else ""


def check_origin(path: Path, configured: str, timeout: int) -> str | None:
    """Warn (not fail) when the on-disk origin differs from the config."""
    if not configured:
        return None
    rc, out = run_git(["-C", str(path), "remote", "get-url", "origin"], None, timeout)
    if rc != 0:
        return None
    actual = out.strip()
    if not actual:
        return None
    if normalize_remote(actual) != normalize_remote(configured):
        return f"origin is {actual}, config says {configured}"
    return None


def read_origin(path: Path, timeout: int) -> str:
    if not (path / ".git").exists():
        return ""
    rc, out = run_git(["-C", str(path), "remote", "get-url", "origin"], None, timeout)
    return out.strip() if rc == 0 else ""


def fill_blank_remotes(
    repos: list[Repo],
    registry: Registry,
    config_path: Path,
    opts: Options,
    write_back: bool,
) -> None:
    """Resolve empty registry values from each repo's on-disk origin.

    Serial on purpose: every call is a fast local git command, and the
    registry must be fully written before the thread pool starts.
    """
    blanks = [r for r in repos if not r.remote]
    if not blanks:
        return
    by_base = {c.base_dir: c for c in registry.collections}
    discovered = 0
    for repo in blanks:
        url = read_origin(repo.path, opts.timeout)
        if url:
            repo.remote = url
            by_base[repo.base_dir].tracked[repo.dir] = url
            discovered += 1
            print(f"  discovered  {repo.dir}  ->  {url}")
    if discovered and write_back and not opts.dry_run:
        try:
            write_registry(config_path, registry)
        except (OSError, ValueError) as exc:
            print(f"warning: {config_path} left untouched: {exc}", file=sys.stderr)
        else:
            print(f"  wrote {discovered} remote URL(s) to {config_path.name}")


# --------------------------------------------------------------------------
# syncing one repo
# --------------------------------------------------------------------------


def sync_repo(repo: Repo, opts: Options) -> Result:
    path = repo.path
    res = Result(index=repo.index, dir=repo.dir, status=UP_TO_DATE, path=path)

    moved_to = opts.moved.get(path)
    if moved_to:
        # Cloning the old path back would recreate it, the entry would stop
        # being stale, and the evidence of the move would be gone for good -
        # leaving two checkouts of one project. This repairs nothing and
        # touches no Registry; it declines to do something probably wrong.
        res.status = SKIPPED
        res.detail = f"looks moved to {moved_to}; run 'sourceget scan'"
        return res

    if not path.exists():
        if not repo.remote:
            res.status = FAILED
            res.step = "resolve remote"
            res.output = "config value is empty and no local clone to read it from"
            return res
        url = resolve_url(repo.remote, opts.prefer)
        if opts.dry_run:
            res.status = PLANNED
            res.detail = f"would clone {url}"
            return res
        path.parent.mkdir(parents=True, exist_ok=True)
        rc, out = run_git(["clone", url, str(path)], None, opts.timeout)
        if rc != 0:
            res.status = FAILED
            res.step = "git clone"
            res.output = out
            return res
        res.status = CLONED
        res.detail = url
        sub_rc, sub_out = update_submodules(path, opts)
        if sub_rc != 0:
            res.status = FAILED
            res.step = "git submodule update"
            res.output = sub_out
            res.detail = ""  # the clone URL would read as a failure reason
        return res

    if not path.is_dir():
        res.status = SKIPPED
        res.detail = "not a directory"
        return res

    if not (path / ".git").exists():
        # Usually a plain directory the user put there, not an error.
        res.status = SKIPPED
        res.detail = "not a git repository"
        return res

    if opts.dry_run:
        res.status = PLANNED
        res.detail = "would pull and fetch --prune"
        warn = check_origin(path, repo.remote, opts.timeout)
        if warn:
            res.warnings.append(warn)
        return res

    warn = check_origin(path, repo.remote, opts.timeout)
    if warn:
        res.warnings.append(warn)

    before = head_commit(path, opts.timeout)

    # Order inherited from pull-all.sh: pull first, then fetch --prune.
    rc, out = run_git(["-C", str(path), "pull"], None, opts.timeout)
    if rc != 0:
        res.status = FAILED
        res.step = "git pull"
        res.output = out
        return res

    rc, out = run_git(["-C", str(path), "fetch", "--prune"], None, opts.timeout)
    if rc != 0:
        res.status = FAILED
        res.step = "git fetch --prune"
        res.output = out
        return res

    sub_rc, sub_out = update_submodules(path, opts)
    if sub_rc != 0:
        res.status = FAILED
        res.step = "git submodule update"
        res.output = sub_out
        return res

    after = head_commit(path, opts.timeout)
    # Compare commit ids rather than grepping for "Already up to date." —
    # that sentence is localised, commit ids are not.
    if before and after and before != after:
        res.status = UPDATED
        res.detail = f"{before[:9]}..{after[:9]}"
    else:
        res.status = UP_TO_DATE
    return res


def update_submodules(path: Path, opts: Options) -> tuple[int, str]:
    if not (path / ".gitmodules").exists():
        return 0, ""
    return run_git(
        ["-C", str(path), "submodule", "update", "--init", "--recursive"],
        None,
        opts.timeout,
    )


def timed_sync(repo: Repo, opts: Options, live: "Live | None" = None) -> Result:
    """Thin wrapper whose only job is timing the whole sync.

    It is also where the live region is told what is in flight, so sync_repo
    stays a function of a repository and its options alone: whether anyone is
    watching is not its concern, and one clock serves both the region and the
    slow-repository report.
    """
    start = time.monotonic()
    if live:
        live.start(repo.dir, start, key=repo.path)
    try:
        res = sync_repo(repo, opts)
    except Exception as exc:  # never let one repo take the pool down
        res = Result(index=repo.index, dir=repo.dir, status=FAILED,
                     path=repo.path, detail=str(exc))
    finally:
        if live:
            live.finish(repo.dir, key=repo.path)
    res.seconds = time.monotonic() - start
    return res


# --------------------------------------------------------------------------
# reporting
# --------------------------------------------------------------------------


def excerpt(text: str) -> list[str]:
    """Pick the lines worth showing from a git failure.

    Short output is shown whole (the file list is useful then); long output
    is filtered down to git's conclusion lines, because tailing the last N
    lines cuts off exactly the `error:` header that explains the failure.
    """
    lines = [ln.rstrip() for ln in text.splitlines() if ln.strip()]
    if not lines:
        return []
    if len(lines) <= 8:
        return lines
    keep = [
        ln
        for ln in lines
        if ln.lstrip().startswith(("error:", "fatal:", "warning:"))
    ]
    return keep[:8] if keep else lines[-6:]


def explain(output: str, path: Path) -> list[str]:
    """Suggest a next step. All four cases were actually hit in practice."""
    low = output.lower()
    hints = []
    if "index.lock" in low and "file exists" in low:
        hints.append(
            f"a git run was interrupted earlier; make sure no git process is "
            f"running, then remove {path}/.git/index.lock"
        )
    if "local changes to the following files would be overwritten" in low:
        hints.append("commit, stash or discard the local changes, then re-run")
    if "untracked working tree files would be overwritten" in low:
        hints.append("move or delete the listed untracked files, then re-run")
    if low.strip().startswith("timed out after"):
        hints.append(
            "raise --timeout; a remote with a huge number of refs can need "
            "several minutes for one fetch"
        )
    return hints


RULE = "=" * 60

ERASE_LINE = "\r\x1b[2K"  # carriage return, then erase the whole line


def human_seconds(seconds: float) -> str:
    """An elapsed time short enough to read at a glance.

    Past a minute a bare second count stops being readable, and the seconds
    are zero-padded so the column does not jitter as the number rolls.
    """
    whole = int(seconds)
    if whole < 60:
        return f"{whole}s"
    return f"{whole // 60}m{whole % 60:02d}s"


class Live:
    """The repositories a sync has in flight, drawn in place on one line.

    Progress lines are printed on completion, so between two of them nothing
    says which repositories are being worked on - and a large clone can hold
    that silence for minutes, which reads as a hang. This says who is still
    running and for how long, longest first, because the one that has been
    running longest is the one being looked for.

    It writes to stderr and only when that is a terminal. stdout keeps its
    contract exactly - the drift note, one line per repository, the summary,
    and no escape codes - so `sync > log` still yields a clean log while the
    terminal still shows what is happening. Somewhere that overwriting in
    place means nothing, drawing nothing is the honest answer.
    """

    def __init__(self, total: int, stream=None):
        self.total = total
        self.stream = sys.stderr if stream is None else stream
        self.active = bool(getattr(self.stream, "isatty", bool)())
        # key -> (name, started). The key defaults to the name, but two
        # Collections may each sync a repository of the same name at once.
        self.running: dict[object, tuple[str, float]] = {}
        self.lock = threading.Lock()  # workers write it, the main thread reads
        self.drawn = False

    def start(self, name: str, at: float, key: object = None) -> None:
        with self.lock:
            self.running[name if key is None else key] = (name, at)

    def finish(self, name: str, key: object = None) -> None:
        with self.lock:
            self.running.pop(name if key is None else key, None)

    def snapshot(self, now: float) -> list[tuple[str, float]]:
        with self.lock:
            items = [(name, now - at) for name, at in self.running.values()]
        # Longest first, then by name so equal ages do not shuffle each tick.
        items.sort(key=lambda item: (-item[1], item[0]))
        return items

    def render(self, now: float, columns: int) -> str:
        """One line, never wider than the terminal.

        A line that wraps cannot be erased by the single-line escape that
        redraws it, so the region would smear down the screen instead of
        staying in one place. Names are dropped from the slow end and counted
        instead; the first is placed unconditionally, because a region that
        drops the very repository it exists to name is worth nothing.
        """
        items = self.snapshot(now)
        if not items:
            return ""
        line = f" running {len(items)}/{self.total}"
        for i, (name, elapsed) in enumerate(items):
            cell = f"  {name} {human_seconds(elapsed)}"
            rest = len(items) - i - 1
            # Reserve the counter's own width now, so bailing out later never
            # has to cut a name in half to make room for it.
            reserve = len(f"  +{rest} more") if rest else 0
            if i and len(line) + len(cell) + reserve > columns:
                line += f"  +{len(items) - i} more"
                break
            line += cell
        return line[:columns]

    def clear(self) -> None:
        if self.active and self.drawn:
            self.stream.write(ERASE_LINE)
            self.stream.flush()
            self.drawn = False

    def draw(self, now: float | None = None, columns: int | None = None) -> None:
        if not self.active:
            return
        if now is None:
            now = time.monotonic()
        if columns is None:
            # One short of the width: a line filling it exactly wraps on some
            # terminals, which is the one thing render() must never allow.
            columns = shutil.get_terminal_size().columns - 1
        line = self.render(now, columns)
        self.clear()
        if line:
            self.stream.write(line)
            self.stream.flush()
            self.drawn = True


def name_width(results: list[Result]) -> int:
    """Column width for the repo name, so every line stays aligned."""
    return max((len(r.dir) for r in results), default=0)


def progress_line(n: int, total: int, res: Result, width: int) -> str:
    idx = f"[{n:>{len(str(total))}}/{total}]"
    cells = [f"{idx} {SYMBOL[res.status]} {res.dir:<{width}}", res.status]
    if res.detail:
        cells.append(res.detail)
    if res.seconds >= SLOW_SECONDS:
        cells.append(f"({res.seconds:.0f}s)")
    return "  ".join(cells)


def report(results: list[Result], elapsed: float) -> int:
    # Real-time output was by completion order; the summary sorts back to
    # config order so it stays easy to look things up.
    results = sorted(results, key=lambda r: r.index)
    buckets: dict[str, list[Result]] = {name: [] for name in BUCKETS}
    for res in results:
        buckets[res.status].append(res)
    width = name_width(results)

    print()
    print(RULE)
    print("Summary")
    print(RULE)
    print(f"  {'Total:':<12}{len(results)}")
    for name in [CLONED, UPDATED, UP_TO_DATE, PLANNED, SKIPPED, FAILED]:
        # Planned only exists under --dry-run; hide the row otherwise.
        if name == PLANNED and not buckets[name]:
            continue
        print(f"  {name.capitalize() + ':':<12}{len(buckets[name])}")
    print(f"  {'Elapsed:':<12}{elapsed:.1f}s")

    # Every non-empty bucket gets itemised except up-to-date, which is the
    # boring majority and would bury everything else.
    for name in [CLONED, UPDATED, PLANNED, SKIPPED]:
        if not buckets[name]:
            continue
        print()
        print(f"{name.capitalize()}:")
        for res in buckets[name]:
            suffix = f"  {res.detail}" if res.detail else ""
            print(f"  {SYMBOL[name]} {res.dir:<{width}}{suffix}")

    warned = [r for r in results if r.warnings]
    if warned:
        print()
        print("Warnings:")
        for res in warned:
            for warning in res.warnings:
                print(f"  ! {res.dir:<{width}}  {warning}")

    slow = sorted(
        (r for r in results if r.seconds >= SLOW_SECONDS),
        key=lambda r: r.seconds,
        reverse=True,
    )
    if slow:
        print()
        print(f"Slowest (>= {SLOW_SECONDS}s):")
        for res in slow[:10]:
            print(f"  {res.dir:<{width}}  {res.seconds:>6.1f}s")

    if buckets[FAILED]:
        print()
        print("Failed:")
        for res in buckets[FAILED]:
            print(f"  {SYMBOL[FAILED]} {res.dir:<{width}}  [{res.tag}]")
        print()
        print("Failure details:")
        for res in buckets[FAILED]:
            print()
            print(f"  {res.dir}  ({res.path})")
            if res.step:
                print(f"    step: {res.step}")
            for line in excerpt(res.output):
                print(f"    | {line}")
            for hint in explain(res.output, res.path):
                print(f"    -> {hint}")

    return 1 if buckets[FAILED] else 0


# --------------------------------------------------------------------------
# entry point
# --------------------------------------------------------------------------


# The descriptions below are laid out by hand and must survive verbatim;
# defaults are stated in the option help where they are worth knowing, rather
# than appended to every option by ArgumentDefaultsHelpFormatter.
HelpFormatter = argparse.RawDescriptionHelpFormatter


DESCRIPTION = """\
Keep a tree of git checkouts in sync, and answer "where does project X live?"

Every command reads the Registry from --config, else $SOURCEGET_CONFIG, else
~/.sourceget/repos.json. There is no fallback to a file beside this script.
"""

EPILOG = """\
Commands are always explicit: there is no default, so a directory named
`find` stays syncable as `sourceget sync find`.

Exit 2 always means unusable input - a missing or malformed Registry, or a
command line this tool cannot parse.
"""

SYNC_DESCRIPTION = """\
Clone or update every Tracked repository, in parallel.

Only Tracked repositories are synced. sync pulls over the checkout, so a
Tracked one is a disposable reference copy; Untracked and Ignored are never
touched.

Patterns name directories relative to base_dir, and are matched the way find
matches: exactly first, case-insensitively, falling back to substring and glob
when nothing matches exactly. So `sync ccloop` syncs ccloop and not
ccloop-extra, `sync loop` still pulls everything under loop/, and `sync ecc`
still selects the directory ECC. Each pattern is resolved on its own, so one
of them naming a repository cannot cancel another's fallback, and a pattern
matching nothing stops the run before anything is touched rather than being
dropped in silence. A fallback is announced on stdout. -f skips the exact
stage. With no pattern, every Tracked repository is synced.

A one-line drift note comes first whenever the Registry and the disk disagree:
repositories on disk in no class, and entries with nothing on disk. sync never
prompts and never repairs either one - a stale Tracked entry is simply one not
cloned yet. Only scan resolves drift.

An entry that looks like it moved - its origin found under another path, and
that path in no class - is skipped rather than cloned. Cloning it back would
recreate the old checkout, the entry would stop being stale, and the evidence
of the move would be gone for good, leaving two checkouts of one project. This
still repairs nothing and writes nothing; it declines to act, and says so.

Progress lines are printed as repositories finish, so on a terminal one more
line is kept redrawn in place naming what is still running and for how long,
longest first. A large clone can hold the gap between two progress lines for
minutes, and that silence reads as a hang.

stdout  the drift note, then one progress line per repository, then a summary
stderr  the live status line while stderr is a terminal, registry write-back
        warnings, and any fatal error. Redirected, the status line is not
        drawn at all: overwriting in place means nothing in a file, and the
        escapes that do it are corruption there.
exit    0 everything synced
        1 at least one repository failed
        2 unusable Registry, or a pattern that matched nothing
"""

FIND_DESCRIPTION = """\
Print where a project lives, one absolute path per line.

Answers from the Registry alone, never from a walk of base_dir, so what an
agent is shown is the set of projects their owner has vetted rather than
whatever happens to sit under base_dir. Tracked and Untracked are both
findable; Ignored never is.

Every hit is checked on disk before it is printed, so a stale Registry can
only ever cost an answer, never hand back a path to something absent.

The query names a directory, and is matched exactly: the whole identity, or
its trailing segments. `ccloop` and `loop/ccloop` both name `loop/ccloop`;
`oop` and `loop` name nothing. Case is ignored unless --case-sensitive.

An exact hit wins outright - nothing merely similar is printed beside it. When
nothing matches exactly, find falls back to the looser question (substring of
the directory name, then of the path, then a glob anchored on the whole
identity) and says so on stderr. `find '*'` reaches everything findable that
way, since no directory is named `*`.

-f skips the exact stage entirely, which is the behaviour of every earlier
version. Under -f the result is never reported as exact, even when the query
happens to name a repository.

Several queries may be given, and each is resolved on its own: one of them
naming a repository says nothing about whether another does, so one exact hit
must not cancel the fallback the others needed. A repository named by two
queries is printed once. Every query has to be answered - handing back two
paths for three questions and calling it success is how a caller acts on a
repository it never asked about while the one it needed is missing.

stdout  absolute paths, one per line, and nothing else
        with --json, one object:
        {query: [...], exact, count, unmatched: [...],
         matches: [{name, path, base_dir, synced, remote, query, exact}]}
        name is relative to base_dir; two Collections may each hold one
stderr  one line per query that fell back, one per query that matched nothing
        when more than one was asked; all silent under --json. stdout is
        flushed first, so where the two are read as one stream - an agent's
        shell, `2>&1` - the paths still come first
exit    0 every query answered
        1 at least one query matched nothing
        2 unusable Registry, or an empty query

`exact` is false whenever the paths came from the fallback or from -f, and on
a hit it also says so per query, since one summary cannot describe several
answers. An agent that needs to be sure it was handed the repository it named,
rather than one that merely resembles it, reads that field.

`synced` is true when sync pulls over that checkout: treat it as a disposable
reference copy and keep no work there. It says what the consequence is, which
is the part that matters at the point of use.
"""

SCAN_DESCRIPTION = """\
Classify every repository under a base dir that the Registry does not know.

Walks every Collection's base dir and stops descending at each repository, so submodules, git
worktrees and vendored clones inside one are never offered. Each unknown
repository is then asked about, one at a time:

  [t]racked    synced by this tool, and findable. A disposable reference
               copy: sync pulls over it, so work left there is lost.
  [u]ntracked  never synced, but findable. Its owner drives its git.
  [i]gnored    never synced, never findable.
  [s]kip       ask again next time. The other three are permanent.

A repository moved from one directory to another leaves both halves of the
drift at once: the old path stale, the new one unclassified. When one entry
and one repository on disk share an origin URL, that pair is offered first,
before any classification question:

  loop/ccloop -> tools/ccloop   moved? [y]es / [n]o

Answering yes moves the entry, keeping its class and its URL - the same
project at a new address. Answering no leaves the old entry alone and asks
about the new repository like any other. Nothing is guessed: the origin is the
proof, never a matching name, and a URL that does not identify exactly one
entry and one repository is passed over in silence. Ignored keeps no URL, so
it is never offered.

The checkout this script lives in is classified Untracked without asking,
with a notice: the answer is always the same, and asking again on every
machine is noise.

Nothing is written until every question has been answered, so Ctrl-C leaves
the Registry exactly as it was. A half-classified Registry would give you no
way to tell which answers had been recorded.

Entries with nothing on disk are reported and never removed: a Tracked one is
simply a repository not cloned yet.

A Collection's ignored_dirs are not walked: nothing beneath one is asked
about, or counted as unclassified by scan or by sync's drift line. Entries
already classified beneath one are untouched - still found and synced.

With several Collections, each repository is named under its base dir as
authored, `~/work/stranger`, so it is clear which one an answer lands in. A
move may cross Collections: the origin is the proof, wherever it turned up.

--json is the non-interactive mode. It asks nothing - a prompt would hang an
agent on stdin - and only reports.

stdout  the prompts and a summary
        with --json, one object:
        {collections: [{base_dir, unclassified, stale:[{name, class}],
                        moved:[{from, to, class, to_base_dir}]}]}
        a move is listed under the Collection holding the stale entry, and
        to_base_dir says where the repository turned up
        an unconfirmed move stays listed as unclassified and stale as well:
        it really is both until someone says otherwise
stderr  directories that could not be read, and any fatal error
exit    0 nothing is left unclassified
        1 repositories are still unclassified (found, or skipped)
        2 unusable Registry, or the Registry could not be written
        130 interrupted; nothing was written
"""

LIST_DESCRIPTION = """\
List every Tracked and Untracked repository, and where it lives. `ls` is the
same command.

An inventory, not a Lookup: it answers from the Registry like find, but an
entry with nothing on disk is listed too, marked missing, because the gaps are
part of what an inventory is for. Ignored is never listed - never appearing
in any result is what Ignored means.

Grouped by Collection, each in Registry Order, Tracked and Untracked side by
side. No git is run, so it is instant.

--heat adds how actively each one is being committed to, read from the local
history of its current branch, and ranks every Collection together by it,
hottest first:

  7d, 30d   commits in the last 7 and 30 days, rolling
  heat      every commit of the last 90 days weighted by a 14-day half-life,
            summed and rounded: recent work counts for more than old work
  last 12 weeks
            one character a week, oldest first, between two bars; blank is
            a week with no commits, and the height is logarithmic up to the
            busiest week in the table

Nothing is fetched, so a Tracked repository's heat is as fresh as its last
sync. A missing entry shows - and sorts last; one whose history git could not
read shows ? just before them, with the reason on stderr.

stdout  one header per base dir, then one line per repository:
          class  name  absolute path  [missing]
        with --json, one object:
        {repos: [{name, path, base_dir, class, present}]}
        name is relative to base_dir, as in find --json
        with --heat as well, each also carries commits_7d, commits_30d,
        heat and weekly (a list, oldest week first), null where unread
stderr  under --heat, one line per repository whose history was unreadable;
        any fatal error
exit    0 listed, even if some entries are missing
        2 unusable Registry
"""

HELP_DESCRIPTION = """\
Print help for sourceget, or for one command. The same as --help.

There is no --json here: help is prose for a reader, and the machine-readable
surface is `find --json`, `list --json` and `scan --json`.

stdout  the help text
stderr  nothing
exit    0, or 2 for an unknown command
"""


def build_parser() -> tuple[argparse.ArgumentParser, dict]:
    """The parser, and the map of command name -> its own parser.

    The map is what `help <cmd>` prints from, so `help` cannot drift out of
    step with the commands that actually exist.
    """
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("-c", "--config", type=Path, default=None, metavar="PATH",
                        help="registry path (default: $SOURCEGET_CONFIG, "
                             "else ~/.sourceget/repos.json)")

    # find and sync ask the same question of the same function, so they take
    # the same two answers to it.
    matching = argparse.ArgumentParser(add_help=False)
    matching.add_argument("-f", "--fuzzy", action="store_true",
                          help="skip the exact stage: match as substring or "
                               "glob, as before")
    matching.add_argument("--case-sensitive", action="store_true",
                          help="match the query literally (default: ignore case)")

    parser = argparse.ArgumentParser(
        prog="sourceget",
        description=DESCRIPTION,
        epilog=EPILOG,
        formatter_class=HelpFormatter,
    )
    sub = parser.add_subparsers(dest="command", metavar="<command>", required=True)

    sync = sub.add_parser(
        "sync",
        parents=[common, matching],
        help="clone or update every Tracked repository",
        description=SYNC_DESCRIPTION,
        formatter_class=HelpFormatter,
    )
    sync.add_argument(
        "patterns",
        nargs="*",
        help="only sync entries whose directory matches, exactly if any does",
    )
    sync.add_argument("-j", "--jobs", type=int, default=DEFAULT_JOBS,
                      help=f"repositories to sync in parallel "
                           f"(default: {DEFAULT_JOBS})")
    sync.add_argument("-t", "--timeout", type=int, default=DEFAULT_TIMEOUT,
                      help=f"per git command timeout, in seconds "
                           f"(default: {DEFAULT_TIMEOUT})")
    sync.add_argument(
        "--prefer",
        choices=["ssh", "http"],
        default=None,
        help="rewrite remote URLs to this protocol when cloning "
             "(default: use the Registry as written)",
    )
    sync.add_argument("-n", "--dry-run", action="store_true",
                      help="report what would happen, touch nothing")
    sync.add_argument("--no-write-back", action="store_true",
                      help="do not persist discovered remote URLs to the Registry")

    find = sub.add_parser(
        "find",
        parents=[common, matching],
        help="print where a project lives",
        description=FIND_DESCRIPTION,
        formatter_class=HelpFormatter,
    )
    find.add_argument("query", nargs="+", metavar="<query>",
                      help="a directory name, matched exactly and "
                           "case-insensitively; several may be given, and "
                           "each is resolved on its own")
    find.add_argument("--json", action="store_true",
                      help="print one JSON object instead of bare paths")

    listing = sub.add_parser(
        "list",
        aliases=["ls"],
        parents=[common],
        help="list every Tracked and Untracked repository and its path",
        description=LIST_DESCRIPTION,
        formatter_class=HelpFormatter,
    )
    listing.add_argument("--json", action="store_true",
                         help="print one JSON object instead of a table")
    listing.add_argument("--heat", action="store_true",
                         help="add commit activity from local history and "
                              "rank by it, hottest first (runs git)")

    scan = sub.add_parser(
        "scan",
        parents=[common],
        help="classify repositories the Registry does not know",
        description=SCAN_DESCRIPTION,
        formatter_class=HelpFormatter,
    )
    scan.add_argument("--json", action="store_true",
                      help="report instead of asking; never touches stdin")

    sub.add_parser(
        "help",
        help="print help for sourceget or for one command",
        description=HELP_DESCRIPTION,
        formatter_class=HelpFormatter,
    ).add_argument("topic", nargs="?", metavar="<command>",
                   help="the command to describe")

    return parser, sub.choices


def run_help(parser: argparse.ArgumentParser, commands: dict, topic: str | None) -> int:
    if topic is None:
        parser.print_help()
        return 0
    if topic not in commands:
        parser.error(f"unknown command {topic!r}")  # exits 2
    commands[topic].print_help()
    return 0


def main(argv: list[str]) -> int:
    parser, commands = build_parser()
    args = parser.parse_args(argv)
    if args.command == "help":
        return run_help(parser, commands, args.topic)
    if args.command == "find":
        return cmd_find(args)
    if args.command == "scan":
        return cmd_scan(args)
    if args.command in ("list", "ls"):
        return cmd_list(args)
    return cmd_sync(args)


def cmd_scan(args: argparse.Namespace) -> int:
    config_path = resolve_config_path(args.config)
    registry = load_registry(config_path)
    drifts = registry_drift(registry)
    moves = find_relocations(drifts)
    several = len(registry.collections) > 1

    if args.json:
        print(json.dumps({
            # One shape whatever the number of Collections (docs/adr/0005):
            # an agent should not have to tell two layouts apart.
            "collections": [
                {
                    "base_dir": str(collection.base_dir),
                    # A candidate stays in both lists until it is confirmed.
                    # It really is unclassified - the repository on disk is
                    # one the Registry does not know, and sync would still
                    # clone the old path back - so dropping it here would exit
                    # 0 and report drift that is not gone.
                    "unclassified": drift.unclassified,
                    "stale": [{"name": name,
                               "class": registry_class(collection, name)}
                              for name in drift.stale],
                    # Listed under the Collection holding the stale entry; the
                    # repository may have turned up under another one.
                    "moved": [{"from": m.old, "to": m.new, "class": m.cls,
                               "to_base_dir": str(m.target.base_dir)}
                              for m in moves if m.source is collection],
                }
                for collection, drift in drifts
            ],
        }, ensure_ascii=False, indent=2))
        return 1 if any(d.unclassified for _, d in drifts) else 0

    confirmed = []
    for move in moves:
        # Before the classification round: being asked to classify a
        # repository that already has a class, under its old address, is a
        # question with no right answer.
        if ask_moved(move, several):
            confirmed.append(move)
    arrived = {(id(m.target), m.new) for m in confirmed}
    departed = {(id(m.source), m.old) for m in confirmed}

    left_stale = [(c, name) for c, drift in drifts for name in drift.stale
                  if (id(c), name) not in departed]
    if left_stale:
        print(f"stale: {len(left_stale)} classified repositories are not on "
              f"disk, left alone (normal for a Tracked entry not cloned yet)")
        for c, name in left_stale:
            print(f"  {c.label(name, several)} ({registry_class(c, name)})")
    to_classify = [(c, name) for c, drift in drifts for name in drift.unclassified
                   if (id(c), name) not in arrived]
    if not to_classify and not confirmed:
        print("nothing to classify")
        return 0

    answers: list[tuple[Collection, str, str]] = []
    for collection, identity in to_classify:
        if identity == self_identity(collection.base_dir):
            # The answer is always the same, and asking again on every machine
            # is noise. A notice, not a silent decision.
            answers.append((collection, identity, UNTRACKED))
            print(f"{collection.label(identity, several)}: untracked, without "
                  f"asking - this is sourceget itself")
            continue
        answers.append((collection, identity,
                        ask(collection.label(identity, several))))

    # Only now, with every question answered - the move round included. An
    # interrupted scan leaves the registry exactly as it found it, because a
    # half-classified one gives the owner no way to tell which answers were
    # recorded.
    for move in confirmed:
        # The class and the URL travel with the repository: it is the same
        # project at a new address, not a new one to classify from scratch -
        # even when that address is in another Collection.
        if move.cls == TRACKED:
            move.source.tracked.pop(move.old, None)
            move.target.tracked[move.new] = move.remote
        else:
            move.source.untracked.pop(move.old, None)
            move.target.untracked[move.new] = move.remote
    recorded = 0
    for collection, identity, choice in answers:
        if choice == SKIP:
            continue
        if choice == IGNORED:
            collection.ignored.append(identity)
        else:
            # Untracked keeps a URL too, so find --json can report a remote
            # without shelling out to git for every hit.
            url = read_origin(collection.base_dir / identity, DEFAULT_TIMEOUT)
            target = (collection.tracked if choice == TRACKED
                      else collection.untracked)
            target[identity] = url
        recorded += 1

    if recorded or confirmed:
        try:
            write_registry(config_path, registry)
        except (OSError, ValueError) as exc:
            die(f"cannot write {config_path}: {exc}")
        noted = [f"{recorded} classification(s)"] if recorded else []
        if confirmed:
            noted.append(f"{len(confirmed)} move(s)")
        print(f"recorded {' and '.join(noted)} in {config_path}")
    skipped = sum(1 for _, _, choice in answers if choice == SKIP)
    if skipped:
        print(f"{skipped} left unclassified; scan will ask again")
    return 1 if skipped else 0


@dataclass
class Entry:
    """One line of list: a findable entry, whether or not it is on disk."""

    name: str
    path: Path
    base_dir: Path
    cls: str
    present: bool


def list_entries(collection: Collection) -> list[Entry]:
    entries = [
        Entry(name=name, path=collection.base_dir / name,
              base_dir=collection.base_dir, cls=cls,
              # A directory, as find requires, so the two never disagree about
              # what is there.
              present=(collection.base_dir / name).is_dir())
        for names, cls in ((collection.tracked, TRACKED),
                           (collection.untracked, UNTRACKED))
        for name in names
    ]
    entries.sort(key=lambda e: sort_key(e.name))
    return entries


@dataclass
class Heat:
    commits_7d: int
    commits_30d: int
    heat: int
    weekly: list[int]  # HEATMAP_WEEKS counts, oldest first


def heat_of(path: Path, now: float, timeout: int) -> tuple[Heat | None, str]:
    """A Repository's Heat from its local history, or why it could not be read.

    The current branch only, not --all: a followed upstream's feature branches
    would inflate the count, and what is merged to the line being followed is
    the work that matters. Committer time, which is when a commit landed on
    that line. Nothing is fetched, so a Tracked repository's Heat is only as
    fresh as its last sync.
    """
    if not (path / ".git").exists():
        # Without this, git would walk up and report the history of whatever
        # repository encloses the directory, as though it were this one's.
        return None, "not a git repository"
    cutoff = int(now - HEAT_HORIZON_DAYS * DAY)
    rc, out = run_git(["-C", str(path), "log", "--format=%ct",
                       f"--max-age={cutoff}", "HEAD"], None, timeout)
    if rc != 0:
        lines = [ln for ln in out.splitlines() if ln.strip()]
        return None, lines[0].strip() if lines else f"git log exited {rc}"
    weekly = [0] * HEATMAP_WEEKS
    week7 = month30 = 0
    weight = 0.0
    for line in out.splitlines():
        # stderr is folded into the output, so a warning can share it with
        # the timestamps even on success; it is not a commit.
        line = line.strip()
        if not line.isdigit():
            continue
        # A clock running ahead makes a commit look newer than now; it is
        # simply the newest there is.
        age = max(0.0, (now - int(line)) / DAY)
        if age >= HEAT_HORIZON_DAYS:
            continue
        week7 += age < 7
        month30 += age < 30
        weight += 0.5 ** (age / HEAT_HALF_LIFE_DAYS)
        if age < HEATMAP_WEEKS * 7:
            weekly[HEATMAP_WEEKS - 1 - int(age // 7)] += 1
    return Heat(week7, month30, round(weight), weekly), ""


def heatmap(weekly: list[int], peak: int) -> str:
    """One character a week, framed so trailing quiet weeks stay countable.

    A quiet week is blank, and any commit at all is at least the lowest bar,
    so "nothing" and "a little" stay apart. The scale is logarithmic up to
    the busiest week across every row: rows still compare, yet one busy
    upstream does not flatten every personal project to the lowest bar, and
    there is no fixed ceiling for an agent's commit rate to pin at.
    """
    def bar(n: int) -> str:
        if n <= 0:
            return " "
        level = math.ceil(len(BARS) * math.log1p(n) / math.log1p(peak))
        return BARS[min(len(BARS), max(1, level)) - 1]
    return "│" + "".join(bar(n) for n in weekly) + "│"


def read_heat(entries: list[Entry]) -> dict[Path, Heat | None]:
    """Heat for every present entry, in parallel like sync; None where git
    could not answer, said on stderr rather than shown as cold."""
    now = time.time()
    present = [e for e in entries if e.present]
    heats: dict[Path, Heat | None] = {}
    with ThreadPoolExecutor(max_workers=DEFAULT_JOBS) as pool:
        futures = {pool.submit(heat_of, e.path, now, DEFAULT_TIMEOUT): e
                   for e in present}
        for fut, e in futures.items():
            heat, why = fut.result()
            heats[e.path] = heat
            if heat is None:
                print(f"warning: cannot read the history of {e.path}: {why}",
                      file=sys.stderr)
    return heats


def heat_order(e: Entry, heats: dict[Path, Heat | None]) -> tuple:
    """Hottest first; then unreadable, then missing, which have no Heat to
    rank by; ties alphabetical."""
    heat = heats.get(e.path)
    if heat is not None:
        rank_ = (0, -heat.heat)
    else:
        rank_ = (1 if e.present else 2, 0)
    return (*rank_, sort_key(e.name), str(e.base_dir))


def cmd_list(args: argparse.Namespace) -> int:
    registry = load_registry(resolve_config_path(args.config))
    groups = [(c, list_entries(c)) for c in registry.collections]
    if args.heat:
        return list_heat([e for _, entries in groups for e in entries],
                         args.json)

    if args.json:
        print(json.dumps({
            # Flat, each entry carrying its base_dir, the way find --json
            # reports hits: a caller iterating repositories should not have to
            # walk a nesting it does not care about.
            "repos": [
                {"name": e.name, "path": str(e.path),
                 "base_dir": str(e.base_dir), "class": e.cls,
                 "present": e.present}
                for _, entries in groups for e in entries
            ],
        }, ensure_ascii=False, indent=2))
        return 0

    width = max((len(e.name) for _, entries in groups for e in entries),
                default=0)
    for i, (collection, entries) in enumerate(groups):
        if i:
            print()
        print(f"{collection.base_dir}")
        for e in entries:
            line = f"  {e.cls:<9}  {e.name:<{width}}  {e.path}"
            print(line if e.present else f"{line}  missing")
    return 0


def list_heat(entries: list[Entry], as_json: bool) -> int:
    """list --heat: one ranking across every Collection, hottest first.

    Not grouped, because "which projects are moving" is one question about
    all of them; the path says which base dir each lives under.
    """
    heats = read_heat(entries)
    entries.sort(key=lambda e: heat_order(e, heats))

    if as_json:
        def fields(e: Entry) -> dict:
            heat = heats.get(e.path)
            if heat is None:
                return {"commits_7d": None, "commits_30d": None,
                        "heat": None, "weekly": None}
            return {"commits_7d": heat.commits_7d,
                    "commits_30d": heat.commits_30d,
                    "heat": heat.heat, "weekly": heat.weekly}
        print(json.dumps({
            "repos": [
                {"name": e.name, "path": str(e.path),
                 "base_dir": str(e.base_dir), "class": e.cls,
                 "present": e.present, **fields(e)}
                for e in entries
            ],
        }, ensure_ascii=False, indent=2))
        return 0

    read = [h for h in heats.values() if h]
    peak = max((n for h in read for n in h.weekly), default=0)
    width = max((len(e.name) for e in entries), default=0)
    # Each number column as wide as its widest value: a busy upstream lands
    # thousands of commits a month.
    w_heat, w7, w30 = (max([len(title)] + [len(str(getattr(h, attr)))
                                           for h in read])
                       for title, attr in (("heat", "heat"), ("7d", "commits_7d"),
                                           ("30d", "commits_30d")))
    weeks = f"last {HEATMAP_WEEKS} weeks"
    cols = max(len(weeks), HEATMAP_WEEKS + 2)  # the frame
    print(f"{'heat':>{w_heat}}  {'7d':>{w7}}  {'30d':>{w30}}  "
          f"{weeks:<{cols}}  {'class':<9}  {'name':<{width}}  path")
    for e in entries:
        heat = heats.get(e.path)
        if heat is not None:
            cells = (f"{heat.heat:>{w_heat}}  {heat.commits_7d:>{w7}}  "
                     f"{heat.commits_30d:>{w30}}  "
                     f"{heatmap(heat.weekly, peak):<{cols}}")
        else:
            mark = "?" if e.present else "-"
            cells = (f"{mark:>{w_heat}}  {mark:>{w7}}  {mark:>{w30}}  "
                     f"{mark:<{cols}}")
        line = f"{cells}  {e.cls:<9}  {e.name:<{width}}  {e.path}"
        print(line if e.present else f"{line}  missing")
    return 0


def cmd_find(args: argparse.Namespace) -> int:
    for query in args.query:
        if not query:
            die("empty query: nothing to look for")
    registry = load_registry(resolve_config_path(args.config))
    matches, unmatched, fell_back = find_all(
        registry, args.query, fuzzy=args.fuzzy,
        case_sensitive=args.case_sensitive)
    # Every query answered, and answered exactly. A query that matched nothing
    # was not answered exactly either, so it counts against this too.
    exact = not unmatched and all(m.exact for m in matches)

    if args.json:
        print(json.dumps({
            "query": args.query,
            # --json is silent on stderr by design, so the fallback has to be
            # visible inside the object or an agent cannot see it at all.
            "exact": exact,
            "count": len(matches),
            "unmatched": unmatched,
            "matches": [
                {
                    "name": m.name,
                    "path": str(m.path),
                    # name is relative to this; two Collections may share it.
                    "base_dir": str(m.base_dir),
                    "synced": m.synced,
                    "remote": m.remote,
                    # Per hit as well as overall: with several queries the one
                    # summary cannot say which of them was answered loosely.
                    "query": m.query,
                    "exact": m.exact,
                }
                for m in matches
            ],
        }, ensure_ascii=False, indent=2))
        return 0 if not unmatched else 1

    for match_ in matches:
        print(match_.path)
    # stdout stays paths and nothing else: everything printed there is
    # consumed as one. Flushed before any note, because a pipe buffers stdout
    # and not stderr: read as one stream, the notes would otherwise arrive
    # first and sit on the line a caller takes as the answer.
    sys.stdout.flush()
    for query in fell_back:
        # Falling back silently would leave the default mode fuzzy in disguise.
        # This line is what separates "this is it" from "this is like it".
        print(f"no exact match for {query!r}, fell back to fuzzy",
              file=sys.stderr)
    if len(args.query) > 1:
        # Only worth saying when there were others: with one query the exit
        # code has already said it, and a line here would put noise on the
        # stderr of `sourceget find X || handle-not-found`. With several, the
        # exit code cannot say which of them went unanswered.
        for query in unmatched:
            print(f"no match for {query!r}", file=sys.stderr)
    # No "N matches" note: the line count already says it, and an agent
    # reading both streams had to filter it out to get at the paths.
    # Every query has to be answered. Handing back two paths for three
    # questions and calling it success is how a caller ends up acting on a
    # repository it never asked about while the one it needed is missing.
    return 0 if not unmatched else 1


def cmd_sync(args: argparse.Namespace) -> int:
    if args.jobs < 1:
        die("--jobs must be at least 1")
    if args.timeout < 1:
        die("--timeout must be at least 1")

    config_path = resolve_config_path(args.config)
    registry = load_registry(config_path)
    # Registry order, Collection by Collection: the summary sorts by index,
    # so it reads grouped by Base Dir.
    repos = [
        Repo(index=i, dir=key, remote=url, base_dir=base)
        for i, (base, key, url) in enumerate(
            (c.base_dir, key, url)
            for c in registry.collections for key, url in c.tracked.items())
    ]
    if not repos:
        die(f"{config_path}: 'tracked_repos' is empty, nothing to sync")
    repos, unmatched, fell_back = select(repos, args.patterns,
                                         fuzzy=args.fuzzy,
                                         case_sensitive=args.case_sensitive)
    if unmatched:
        # Before the network, and before a single repository is touched: being
        # asked to sync something that is not there is a broken command line,
        # and syncing the rest of it anyway buries that under the report.
        asked = ", ".join(repr(p) for p in unmatched)
        die(f"no repository matched {asked}")

    drifts = registry_drift(registry)
    opts = Options(
        prefer=args.prefer,
        timeout=args.timeout,
        dry_run=args.dry_run,
        moved={m.source.base_dir / m.old: m.new
               for m in find_relocations(drifts, args.timeout)},
    )

    mode = ", dry-run" if args.dry_run else ""
    into = ", ".join(str(c.base_dir) for c in registry.collections)
    print(f"=== Syncing {len(repos)} repos into {into} "
          f"(jobs={args.jobs}{mode}) ===")
    for pattern in fell_back:
        # Same reason as find's: a fallback that says nothing is a fuzzy
        # default wearing an exact one's name. Here it goes to stdout, with
        # the rest of the progress report.
        print(f"no repository matched {pattern!r} exactly, fell back to fuzzy")
    report_drift(drifts)

    fill_blank_remotes(repos, registry, config_path, opts,
                       write_back=not args.no_write_back)
    print()

    total = len(repos)
    width = max(len(repo.dir) for repo in repos)
    started = time.monotonic()
    results: list[Result] = []
    live = Live(total)
    with ThreadPoolExecutor(max_workers=args.jobs) as pool:
        pending = {pool.submit(timed_sync, repo, opts, live) for repo in repos}
        done = 0
        while pending:
            # A timeout rather than a ticking thread: waiting for the next
            # result is already a wait, and expiring it is the redraw cue.
            try:
                # Completion order, NOT submission order: one slow repo would
                # otherwise block every later line and look like a hang.
                for fut in as_completed(set(pending), timeout=REDRAW_SECONDS):
                    pending.discard(fut)
                    res = fut.result()
                    results.append(res)
                    done += 1
                    # Erase first: the region and this line share a terminal,
                    # and a half-erased region would be left sitting above it.
                    live.clear()
                    print(progress_line(done, total, res, width))
                    live.draw()
            except PoolTimeout:
                pass
            live.draw()
    live.clear()

    return report(results, time.monotonic() - started)


if __name__ == "__main__":
    try:
        sys.exit(main(sys.argv[1:]))
    except KeyboardInterrupt:
        print("\ninterrupted", file=sys.stderr)
        sys.exit(130)
